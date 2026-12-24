# 126 — `import_fmg.py` puts the raw seed in a filename and trusts the dump's shape

**Status:** proposed
**Priority:** P2 — robustness: malformed dumps crash the importer loudly, and bool/NaN values produce silently wrong output (P1-flavoured)
**Area:** `dnd-mapping/src/import_fmg.py`, `dnd-mapping/tests/test_import_fmg.py`
**Found by:** the 2026-12-21 code review; re-verified against main `def5101` on 2026-12-23

## Problem

`import_file()` builds the output filename from two values taken straight out
of the dump (`dnd-mapping/src/import_fmg.py:577-582`):

    seed = info.get("seed")
    suffix = str(seed)[-4:] if seed not in (None, "") else "noseed"
    slug = f"{slugify(info.get('mapName') or 'unnamed')}-{suffix}"

The name goes through `slugify()`; the seed suffix does not. Four more spots trust the
file's shape: `slugify()` calls `name.lower()` (`:193-195`); `_latitude_of()` calls `.get()`
on whatever sits under `geography` and `coordinates` (`:360`), and its guard
`isinstance(height, (int, float))` (`:362-365`) lets `bool` through and never inspects `y`;
the neighbour lookup tests `n in state_by_id` with an unhashable `n` (`:448-451`).

Check run 2026-12-23 — hand-made full-JSON dumps through the real
`import_file()`, `OUT_DIR` pointed at a scratch directory:

- `seed: "12:34"` → suffix `2:34`, path `…-2:34.yaml`. On NTFS that is an
  alternate data stream: `import_file()` returned OK, but the directory holds
  a 0-byte file `…-2` whose `34.yaml` stream carries the yaml. No `*.yaml`
  exists for the staging glob ("import_fmg.py wrote no candidate yaml",
  `studio/routers/maps.py:860`).
- `seed: "12/34"` → `FileNotFoundError`; `seed: "a*b?"` → `OSError: [Errno 22] Invalid argument`;
  `mapName: 123` → `AttributeError: 'int' object has no attribute 'lower'`; `geography: [1]` or
  `geography.coordinates: [1]` → `'list' object has no attribute 'get'`; `neighbors: [[1]]` →
  `TypeError: unhashable type: 'list'`.
- bool/NaN values do **not** crash the importer — they are silently wrong:
  `info.height: true` → `latitude: -35910.0`; `latN: true` → `latitude: -49.0`; a burg `y`
  or `height` of `NaN` → `latitude: .nan`. The review called this a crash; the
  re-verification corrects it. Silent wrongness is the P1-flavoured edge of this P2 ticket.

Reach today: the studio validates the seed (`studio/routers/maps.py:72`,
`_SEED_RE = ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`) and the headless runner writes
a string `mapName`, so the filename cases need the CLI or a hand-made dump —
the CLI catches them (`import_fmg.py:612-617`, exit 1). Latitude is unguarded.

## Proposal

1. `import_file()`: sanitise the suffix — characters outside `[A-Za-z0-9_-]` (the class
   `_SEED_RE` allows) become `-`, then the last four, as today; empty → `noseed`. Well-formed
   seeds keep their filenames; collisions are separated by ticket 87's content-hash widening.
2. `slugify()`: start from `str(name)` — the filename degrades, `meta.map_name`
   stays a faithful copy.
3. `_latitude_of()`: `_dict()` both hops; accept `height`, `latN`, `latT` and
   `y` only as a non-bool `int`/`float` that `math.isfinite()`. Anything else
   means no latitude, the answer the docstring already promises.
4. Neighbour lookup: skip an entry that is not a non-bool `int` before the
   membership test.

Out of scope: the studio's seed validation (already right); the `.map`
section matcher and `_SIGNATURES`; any change to well-formed output bytes.

## Acceptance criteria

All in `dnd-mapping/tests/test_import_fmg.py` (zero-dependency direct run;
new tests join the `__main__` list at `:528`; `OUT_DIR` via `import_to()`).

- [ ] Seeds `12:34`, `12/34`, `a*b?` each import to a real `*.yaml` directly
      under the redirected `OUT_DIR`; digits, letters, `_`, `-` keep today's
      suffixes — pinned by `test_seed_suffix_is_filename_safe`
- [ ] `mapName` `123`/`["x"]`, `geography` `[1]`, `coordinates` `[1]`,
      `neighbors` `[[1]]` all import and write a file — pinned by
      `test_malformed_shapes_import_without_crashing`
- [ ] `height: true`, `latN: true`, burg `y` `NaN`, `height` `NaN` yield no
      `latitude` key (yaml loaded back); a well-formed dump still does —
      pinned by `test_latitude_degrades_to_absent_on_bool_and_nan`
- [ ] Good dumps unchanged — `test_full_import`,
      `test_seedless_dump_gets_a_noseed_suffix`, `test_ticket_87_hardening`
      pass untouched

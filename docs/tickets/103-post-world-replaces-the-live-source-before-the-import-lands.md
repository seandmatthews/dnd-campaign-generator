# 103 — `post_world` replaces the live source before the import lands

**Status:** proposed
**Priority:** P1 — a failed import leaves `world/` silently out of sync (plus a P3 copy-atomicity point)
**Area:** `studio/routers/maps.py`, `studio/engines.py`, `studio/tests/test_world_gen.py`, `studio/tests/test_maps.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`post_world`'s job (`studio/routers/maps.py:737-899`) swaps the live world
BEFORE the step that can fail. In order:

    engines.copy_file(source, aside)        # :823  old source.json -> world/genesis/
    engines.copy_file(dump, source)         # :825  overwrites live world/source.json
    for other_src in world.glob("source.*"):
        ... other_src.unlink()              # :828-833  source.map etc., no copy kept
    rc, lines = engines.run_py(..., "src/import_fmg.py", str(dump), ...)  # :841-843
    if rc != 0: raise RuntimeError("import_fmg.py failed ...")            # :844-846
    ...
    engines.copy_file(cand, world / "geography.yaml")    # :862  success only
    spine.write_text_atomic(world / "options.yaml", ...)  # :887  success only
    finally: shutil.rmtree(tmp, ignore_errors=True)      # :898-899 — nothing restored

When `import_fmg.py` fails (or writes no candidate, :858-861) the job
errors, but the campaign now holds the NEW dump in `world/source.json`
beside the OLD `geography.yaml` and `options.yaml`, and
`spine.world_source` (`studio/spine.py:705-712`) resolves the new dump.
Nothing says so: the next map render draws the new world while the
geography describes the old one. A `source.map` genesis record is deleted
outright — ticket 60's `world/genesis/` preservation covers `source.json`
only. There is a side effect on failure too: the old dump is copied into
`genesis/` although nothing was replaced.

Verified against `def5101` by reading the job (no live FMG run). The
existing `test_world_job_engine_failure_is_a_job_error` covers only a
HEADLESS failure, which happens before the swap.

Secondary, P3: every copy in the map routes is `engines.copy_file`, a bare
`shutil.copy2` (`studio/engines.py:481-485`) — `maps.py:672, 823, 825, 862,
1085, 1087`. A reader that opens the file mid-copy (GET geography, the
world-map render) sees a truncated file or a parse error.
`copy_file_atomic` (`engines.py:488-512`) exists for exactly this and is
used only inside engines.py.

## Proposal

1. Reorder the job so nothing live changes until every fallible step has
   succeeded: headless FMG → `import_fmg.py` → resolve `cand` → render
   `map.svg` from the TMP dump (the same bytes; still best-effort) → and
   only then the live swap: preserve the old `source.json` to
   `world/genesis/` (as today); copy every OTHER `source.*` sibling into
   `world/genesis/` under its own name (same `-2`, `-3` suffixing) before
   it is removed; put the dump at `source.json`; remove the siblings;
   put `cand` at `geography.yaml`; write `options.yaml`. The create/force
   re-check (:746) and the snapshot message (:893) are unchanged.
2. The swap sequence itself can still fail on an I/O error (disk full, an
   AV lock). It is deliberately NOT turned into a `publication.publish`
   transaction here: the dump is tens of MB and would ride into every
   transaction's before/after images. Out of scope.
3. P3: replace the six `engines.copy_file` calls in `maps.py` with
   `engines.copy_file_atomic` (same copy2 metadata, unique tmp + replace).

Out of scope: converting the world swap to a publication transaction;
`engines.copy_file` itself (other callers may keep it).

## Acceptance criteria

- [ ] An `import_fmg.py` failure leaves `world/source.json`,
      `world/geography.yaml` and `world/options.yaml` byte-identical and
      adds nothing under `world/genesis/` — pinned by
      `studio/tests/test_world_gen.py::test_world_job_failed_import_leaves_the_live_world_untouched`
- [ ] A successful force regen removes a `world/source.map` sibling only
      after a copy of it exists under `world/genesis/` — pinned by
      `studio/tests/test_world_gen.py::test_world_job_preserves_a_source_map_sibling_before_removing_it`
- [ ] The genesis record is still preserved and a clean run still lands —
      pinned by the unchanged passes of
      `studio/tests/test_world_gen.py::test_world_force_regen_preserves_the_genesis_record`
      and `studio/tests/test_world_gen.py::test_world_job_fake_fmg_copies_dump_and_geography`
- [ ] (P3) No map route copies with a plain copy: `studio/routers/maps.py`
      contains no `engines.copy_file(` and a city job's artifact copies all
      pass through `copy_file_atomic` — pinned by
      `studio/tests/test_maps.py::test_map_routes_copy_artifacts_atomically`

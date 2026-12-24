# 120 — worldmap crashes on missing cell columns and non-numeric burgs

**Status:** proposed
**Priority:** P2 — robustness on a hostile or odd dump; the failure is loud but unreadable
**Area:** `studio/worldmap.py`, `studio/tests/test_world_map.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`render_world_map` promises to raise "ValueError with an honest reason when
a dump cannot be drawn" (`studio/worldmap.py:229-231`). Two shapes escape
that contract out of `render_dump_svg`.

1. Missing columns. Only `v` is required; `f` and `state` are fetched and
   measured with no presence check:

       cells = pack.get("cells")
       if not verts or not isinstance(cells, dict) or "v" not in cells:  # :121
           raise ValueError(...)
       f = cells.get("f")        # :126
       s = cells.get("state")    # :127
       ...
       if not (len(f) == len(s) == n_cells)):   # :129 — len(None)

2. Burg coordinates. A missing `x` or `y` is skipped; a non-numeric one is
   formatted (:185-194):

       if b.get("x") is None or b.get("y") is None:
           continue
       ...
       f'<circle cx="{b["x"]:.1f}" cy="{b["y"]:.1f}" ...'

   The state-pole label has a numeric guard — "a malformed pole (wrong
   shape, non-numbers) must not raise inside the render — skip the label,
   keep the map" (:207-211). The burg has none.

Reproduced against `def5101` by calling `render_dump_svg` on a small dump:

- `cells.f` removed → `TypeError: object of type 'NoneType' has no len()`;
  same for `cells.state`;
- burg `x` as a list or a dict → `TypeError: unsupported format string
  passed to list.__format__`; burg `x` as `'12'` → `ValueError: Unknown
  format code 'f' for object of type 'str'` — a ValueError, but Python's,
  not a reason;
- control: a malformed state pole → OK, label skipped.

Downstream: `post_world_map`'s job calls `render_world_map` bare
(`studio/routers/maps.py:926`), so the job fails carrying the raw text;
the world-gen job logs it as "world/map.svg skipped: object of type
'NoneType'…" (`maps.py:872-877`).

## Proposal

1. After the `v` guard, require the columns: `f` and `s` must both be
   lists, else `ValueError("unsupported dump: cells.f and cells.state must
   be lists — …")`; then the existing length check with its message.
2. Burgs get the pole's rule: skip any burg whose `x` or `y` is not an
   `int`/`float` (bools excluded), keep the map, and count it — the
   returned info gains `"burgs_skipped": n` beside `burgs`, so a skip is
   visible the way `fences_skipped` is in review.
3. Safety net in the dispatcher: `render_world_map` wraps `render_dump_svg`
   so a `TypeError`, `AttributeError`, `KeyError` or `IndexError` from any
   other malformed shape is re-raised as `ValueError("unsupported dump:
   <type>: <message>") from e`. Nothing is written on a refusal — the SVG
   write is the last statement (:225) and stays there.

Out of scope: validating every field of the dump up front; the
`.map`-embedded path, which already answers `ValueError`.

## Acceptance criteria

- [ ] A dump without `cells.f` or `cells.state` raises a `ValueError` that
      names the columns, and writes no file — pinned by
      `studio/tests/test_world_map.py::test_render_dump_svg_refuses_missing_cell_columns_as_a_value_error`
- [ ] Non-numeric burg coordinates are skipped — the map renders and the
      burg is counted in `burgs_skipped` — for the string, list and dict
      shapes — pinned by
      `studio/tests/test_world_map.py::test_render_dump_svg_skips_burgs_with_non_numeric_coordinates`
- [ ] Any other malformed shape reaching the dispatcher surfaces as a
      `ValueError` starting "unsupported dump:" — pinned by
      `studio/tests/test_world_map.py::test_render_world_map_reports_malformed_dumps_as_value_error`
- [ ] The existing honest-failure and success contracts hold — pinned by
      the unchanged passes of
      `studio/tests/test_world_map.py::test_world_map_unrenderable_dump_fails_the_job_honestly`
      and `studio/tests/test_world_map.py::test_world_map_renders_schematic_from_json_dump`

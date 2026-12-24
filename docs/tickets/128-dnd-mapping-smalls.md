# 128 — dnd-mapping smalls: cave floor on the grid edge, `extract()`'s door edge, the runner's dump

**Status:** proposed
**Priority:** P3 — polish: three small, independent defects
**Area:** `dnd-mapping/src/battlemap.py`, `dnd-mapping/vendor-patches/fmg/headless-export.test.ts`, `dnd-mapping/tests/` (zero-dependency direct runs; new tests join each suite's `__main__` list)
**Found by:** the 2026-12-21 code review; re-verified against main `def5101` on 2026-12-23

## Problem

### A. `gen_cave()` lets floor cells reach the grid edge
`_cave_cavity()` (`dnd-mapping/src/battlemap.py:392-420`) reserves no border and `gen_cave()`
marks the largest cavity straight into `cells` (`:435-437`); `_cell_walls()` rings every
floor/rock boundary, the grid edge included (`:239-246`), centred on the boundary line
(`:266-273`, `T = 0.25`) — so an edge cell puts half its wall outside the canvas.
Check 2026-12-23 — real `gen_cave(str(seed))` for seeds "0".."40", scratch `SITES_DIR`, then
render → tiny PNG → wrap → `atlas_import_port`:

- floor on row 0/29 or column 0/45 in **9 of 41 seeds (22%)**: 6, 7, 10, 14, 15, 22, 26, 27, 28;
  in each, 3 wall rings have a vertex outside `[0, 46·mpg] × [0, 30·mpg]`;
- the importer port refuses none (`skipped/outside = 0`; it tolerates one cell around the
  image, `tests/atlas_import_port.py:69-72`), but the contract assertion "every wall segment
  lies on the image" (`tests/test_uvtt_contract.py:85-89`) fails for exactly those seeds;
  that test runs only seed "20261023", which is clean.

### B. `extract()`: a synthetic zero-length edge, and X unclamped
- `:121` picks the door's edge with `sorted(zip(ring, ring[1:] + ring[:1]), key=lambda e:
  -(e[0][1] + e[1][1]))[0]`. settlemaker rings are closed (`raw[0] == raw[-1]`), so the last
  pair is a zero-length edge, closing vertex to first. It never wins on the tracked GeoJSON
  (the first vertex is clamped to y = 0, the smallest y-sum) but wins whenever the closing
  vertex is the strictly lowest point after clamping — a door on a corner vertex at `angle = 0`.
- `to_m()` (`:109-112`) clamps y (`max(0.0, …)`) and leaves x alone. The real `extract()`
  against `worlds/ruravaqan/ruravaqan.geojson` (output re-pointed at scratch) puts `b2472`
  at x −31.31…26.27 m and `b2474` at x 24.97…94.81 m in a 70.10 m scene; door `b2474 door`
  lands at `[79.33, 0.0]` — off-canvas. Importer port: 1 door of 2 placed,
  `skipped/outside = 2`, walls off the image.

### C. The headless runner serialises `Int8Array`/`Int16Array` as objects
`dnd-mapping/vendor-patches/fmg/headless-export.test.ts:127-134` converts
`Uint8Array || Uint32Array || Int32Array || Float32Array || Float64Array || Uint16Array` —
not `Int8Array`/`Int16Array`. At the pinned FMG commit `pack.cells.t` is an `Int8Array`
(`src/generators/features-generator.ts:263`, `:324`) and `pack.cells.s` an `Int16Array`
(`src/generators/resample.ts:88`). `node -e` check: each serialises as `{"0":1,"1":-1,…}` —
88,897 bytes at 10k cells against 20,001 as an array, ~138 KB extra per dump. Nothing in this
repo reads `t` or `s`: bloat and a trap, not a wrong result.

## Proposal

A. `_cave_cavity()`: after the smoothing passes, clear the outermost ring (`grid[0][x]`,
   `grid[rows-1][x]`, `grid[y][0]`, `grid[y][cols-1]`) before the flood fill. Accepted
   consequence: the nine seeds generate a different site; `campaign-data/maps/sites/` is scratch.
B. `extract()`: (1) walk real edges only — `zip(ring, ring[1:])` on a closed ring, skipping
   equal-point pairs. Firm. (2) The X overhang is NOT decided here: see "Ruling needed
   (user)" below. Until it is ruled, the off-canvas geometry stays as it is.
C. Replace the six `instanceof` tests with `ArrayBuffer.isView(v) && !(v instanceof DataView)`,
   or at least add `Int8Array`/`Int16Array` (FMG's `TypedArray`, `src/types/PackedGraph.ts:20`).

Out of scope: regenerating the tracked `worlds/ruravaqan/scenes/harbour-quay/` records — they
predate ticket 87's y clamp (`33e21b7`; last committed 2026-09-22) and need the real rasterizer.

## Ruling needed (user)

B(2), the X overhang in `extract()`. Two honest answers, and they shape the
tracked `harbour-quay` scene differently:

- **Clamp X as Y is clamped** (`min(w_m, max(0.0, …))`): two lines, but it flattens the
  overhanging warehouses onto the canvas edge — `b2472` becomes a 0 m-wide sliver at x = 0,
  as the y clamp already did to `b2474` (y 0.0…0.0).
- **Re-crop the GeoJSON strip to the scene** (`worlds/ruravaqan/ruravaqan.geojson`): the
  buildings keep their shape and the scene gets its edges back, but a tracked world file
  changes and the scene must be regenerated with the real rasterizer.

Until the ruling this ticket ships A, B(1) and C alone.

## Acceptance criteria

- [ ] A: every `gen_cave` wall polygon lies inside the canvas for seeds "0".."40" — pinned by
      `dnd-mapping/tests/test_battlemap.py::test_cave_walls_stay_on_canvas_for_every_seed`
- [ ] A: the consumer contract holds for the nine seeds — pinned by
      `dnd-mapping/tests/test_uvtt_contract.py::test_cave_contract_holds_across_seeds`
      (`assert_consumer_contract` per seed); `test_cave_entrance_breaches_wall_and_sparse_seeds_never_crash`
      and `test_walls_hug_the_floor_cells` pass unchanged
- [ ] B(1): on a synthetic closed ring whose first vertex is the strictly lowest point, the door
      sits at the midpoint of a real edge — pinned by
      `dnd-mapping/tests/test_battlemap.py::test_extract_ignores_the_synthetic_zero_length_edge`
- [ ] B(2): only once ruled — if clamping: against the tracked GeoJSON (output re-pointed at a
      temp dir), every door `at` and building vertex lies within `[0, w_m] × [0, h_m]`, pinned by
      `dnd-mapping/tests/test_battlemap.py::test_extract_keeps_doors_and_footprints_on_canvas`;
      if re-cropping: a pin that the regenerated scene's doors and footprints all lie on the
      canvas, named when that work starts
- [ ] C: the runner's replacer handles every typed array — textually, like
      `test_headless_runner_stamps_from_the_checkout`, in
      `dnd-mapping/tests/test_provenance.py::test_headless_runner_serialises_every_typed_array`;
      and, integration tier, `studio/tests/test_integration.py::test_fmg_headless_seam` asserts
      `pack.cells.t` and `pack.cells.s` are JSON arrays

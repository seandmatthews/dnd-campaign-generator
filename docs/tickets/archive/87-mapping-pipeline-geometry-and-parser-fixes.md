# 87 — Fix mapping pipeline geometry, provenance, FMG parser crashes, and test assertions

**Status:** completed (2026-12-03)
**Priority:** P2 — `gen-city.mjs` writes `settlemaker_version: "undefined"`; `battlemap.py` emits floating doors and blocked cave entrances; `import_fmg.py` has OOM DoS and null-field crashes; mapping tests silently pass under pytest
**Area:** `dnd-mapping/scripts/gen-city.mjs`, `dnd-mapping/scripts/render-scene-png.mjs`, `dnd-mapping/src/battlemap.py`, `dnd-mapping/src/import_fmg.py`, `dnd-mapping/tests/test_battlemap.py`, `dnd-mapping/tests/test_uvtt_contract.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **`gen-city.mjs` dead version provenance & browser-JSON bugs (`dnd-mapping/scripts/gen-city.mjs:31-41, 79, 213, 260-292, 303-312, 443-446`):**
   - `readSettlemakerVersion()` is defined on line 31 and **never called**; line 445 omits `settlemakerVersion`, writing `settlemaker_version: "undefined"` into every generated `params.yaml`.
   - `deriveOceanBearing()` and `deriveBiome()` assume `world.cells` is columnar (`world.cells.t`/`p`/`biome`), silently dropping biome and defaulting `oceanBearing = 180` on browser full JSON exports where `pack.cells` is an array of per-cell dicts.
   - Line 79 `text.startsWith("{")` fails on UTF-8 BOM / leading whitespace; `cellToBurg` maps `undefined` if any burg lacks `cell`.
2. **`battlemap.py` & `render-scene-png.mjs` geometry, rendering, and validation bugs (`dnd-mapping/src/battlemap.py:44-61, 80-124, 259-306, 336-411, 427-574, 628-667`, `dnd-mapping/scripts/render-scene-png.mjs:43, 56`):**
   - **Floating dungeon doors (`lines 286-306, 340-342`):** Door centers are placed at `(by + 0.5) * mpg` — half a grid square *inside* rooms, leaving open gaps on both sides of the door between the wall line and the door leaf in Foundry/Atlas VTT.
   - **Cave entrance behind unbroken solid wall (`lines 260-263, 403-409`):** `_cell_walls` emits a continuous solid `line_of_sight` wall across `north`'s top edge with no gap for the entrance portal.
   - **Empty-cavity crash (`lines 371-403`):** `gen_cave()` crashes at `min(best, ...)` with `ValueError` on seeds that smooth to 0 floor cells.
   - **`pixels_per_grid` ignored & `_png_size()` crash (`lines 44-61, 485-486, 546-574`):** `render()`/`wrap()` hardcode global `70px` / `1.524m`, failing `render-scene-png.mjs`'s size check on non-70px scenes; `_png_size()` unpacks `data[16:24]` without checking length or PNG magic bytes.
   - **Other `battlemap.py` & `render-scene-png.mjs` bugs:** Unescaped `backdrop`/`color` attributes in SVG (XML injection) and duplicate light SVG `id`s; empty `.uvtt` filename slug on non-ASCII names (writes `.uvtt`); `--name ""` bypasses traversal guard and writes in parent dir; `--rooms <= 0` creates empty dungeon; `gen_camp()` rect (`70.0×46.0m`) mismatches grid (`70.104×45.72m`); `extract()` crashes with no harbour buildings and extends warehouse walls into negative Y; `render-scene-png.mjs:43` suggests `pnpm` (violating npm-only contract) and line 56 uses an unanchored SVG width/height regex.
3. **`import_fmg.py` OOM DoS, BOM/null crashes, and collision overwrite (`dnd-mapping/src/import_fmg.py:54-116, 173-182, 347-478, 502-511`):**
   - `_cell_centers()` allocates `range(max(centers) + 1)` — a malformed cell `{"i": 1000000000}` causes OOM; vertex `p` lacks length/type guards.
   - `text.startswith("{")` fails on UTF-8 BOM / leading whitespace.
   - Explicit JSON `null` / missing fields (`cultures`, `population`, `x`, `y`, `discharge`, `length`, `cells`, `lore`, `graph`, state/culture `name`, `< 2`-line `.map`) raise unhandled `AttributeError`/`KeyError`/`TypeError`/`IndexError`.
   - `"seed": str(info.get("seed"))` emits literal `"None"` for seedless JSON exports.
   - `_SIGNATURES` breaks on pretty-printed JSON or renamed religion 0; collision widening hashes only `seed` instead of output content, silently overwriting distinct worlds sharing name+seed.
4. **Silent-pass pytest claim (`dnd-mapping/tests/test_battlemap.py:30-33`, `test_uvtt_contract.py:29-30`):**
   - Both files claim pytest-clean real asserts, but `ok()` only appends to `FAILED` without `assert`, so running `pytest` on them passes 100% even when every check fails.

## Proposal

1. `gen-city.mjs`: call `readSettlemakerVersion()` and pass `settlemakerVersion` to `paramsYaml()`; support both columnar and per-cell-array `world.cells` in `deriveOceanBearing()`/`deriveBiome()`; strip UTF-8 BOM + trim before `{` check; skip burgs with undefined `cell`.
2. `battlemap.py` & `render-scene-png.mjs`:
   - Place dungeon door centers on the breached wall edge (`by * mpg`, `(by + 1) * mpg`, `bx * mpg`, `(bx + 1) * mpg`) so door leaves seal the wall gap cleanly.
   - Omit/cut the wall segment at the cave entrance portal (or place the portal collinear with the wall gap), and retry/seed-fallback in `gen_cave()` if `best` is empty.
   - Derive `render()`/`wrap()` scale from `scene["pixels_per_grid"]` and `scene["meters_per_grid"]`; verify PNG magic bytes and length in `_png_size()`.
   - Escape all SVG attributes via `xt()`, use unique light `id`s, default empty UVTT slug to `"scene"`, reject empty `--name` and `--rooms < 1`, align `gen_camp()` rect to exact grid meters, guard `extract()` empty harbour/negative Y, update `render-scene-png.mjs` error message to npm/`setup-tools.py`, and anchor the `<svg ...>` dimension regex.
3. `import_fmg.py`:
   - Store `_cell_centers()` as a sparse `dict[int, tuple]` (no dense `range(max + 1)` allocation) with vertex bounds checks; strip BOM/whitespace before `{` detection; use `(val or 0)` / `isinstance` guards across all JSON/`map_opts` fields; omit or use `""` instead of `"None"` for absent seeds; harden `.map` section matching; hash content `text` on filename collision widening.
4. `test_battlemap.py` & `test_uvtt_contract.py`: add `assert cond, label` (or raise in `ok()` under pytest) so pytest actually fails on failed checks.

## Acceptance criteria

- [x] `gen-city.mjs` writes the real `settlemaker` package version (never `"undefined"`) and computes ocean bearing & biome from array-shaped browser full JSON exports — pinned by `dnd-mapping/tests/test_provenance.py::test_gen_city_emits_real_settlemaker_version`
- [x] Dungeon doors lie on breached wall lines (zero gap), cave entrance has a wall breach for its portal, `gen_cave()` never crashes on sparse seeds, non-70 `pixels_per_grid` renders & wraps consistently, and `_png_size()` rejects truncated/non-PNG files — pinned by `dnd-mapping/tests/test_battlemap.py` and `dnd-mapping/tests/test_uvtt_contract.py`
- [x] `import_fmg.py` handles sparse huge cell indices without OOM, UTF-8 BOM JSON, explicit JSON `null` fields, seedless JSON (no `"None"`), and distinct-content collision widening — pinned by `dnd-mapping/tests/test_import_fmg.py`
- [x] `test_battlemap.py` and `test_uvtt_contract.py` actually fail under `pytest` when an `ok()` assertion is false — verified by unit check

## Implementation notes (2026-12-03)

- `dnd-mapping/scripts/gen-city.mjs`: called `await readSettlemakerVersion()` and passed `settlemakerVersion` into `paramsYaml()`; added support for array-shaped browser full JSON `world.cells` in `deriveOceanBearing()` and `deriveBiome()`; stripped UTF-8 BOM + leading whitespace before `{` check; filtered burgs missing `cell` out of `cellToBurg`.
- `dnd-mapping/scripts/render-scene-png.mjs`: replaced `pnpm` guidance with `python setup-tools.py` / `npm install --no-save`; anchored SVG width/height extraction strictly to the opening `<svg ...>` tag.
- `dnd-mapping/src/battlemap.py`: added `_door_position()` to place dungeon doors directly on breached wall edges; added `omit_edges` to `_cell_walls()`/`_floor_features()` so `gen_cave()` leaves a real wall breach at the entrance portal; added deterministic retry + central-cavern fallback in `gen_cave()` so sparse seeds never crash; derived render/wrap scale from `scene["pixels_per_grid"]` and `scene["meters_per_grid"]`; validated PNG signature/IHDR/length in `_png_size()`; escaped all SVG attributes via `xt()` and assigned unique light gradient IDs; defaulted empty UVTT slugs to `"scene"`; rejected empty `--name` and `--rooms < 1`; aligned `gen_camp()` rect to exact grid meters; guarded `extract()` against empty harbour buildings and clamped negative Y coordinates.
- `dnd-mapping/src/import_fmg.py`: replaced dense `range(max + 1)` with sparse `dict` in `_cell_centers()` plus vertex validation; read UTF-8 BOM with `utf-8-sig` + `lstrip()` check; guarded `< 2`-line `.map` files and added structural `.map` section matching for pretty-printed JSON and renamed religion 0; guarded explicit JSON `null` fields across `summarize()`; emitted `""` instead of `"None"` for absent seeds; widened colliding filenames using a content hash (`text`) rather than `seed` alone.
- `dnd-mapping/tests/test_battlemap.py`, `test_uvtt_contract.py`, `test_provenance.py`, `test_import_fmg.py`: made `ok()` raise `AssertionError` under `pytest` and added regression tests covering every AC. All direct runs and `pytest` runs pass (16/16 in pytest).

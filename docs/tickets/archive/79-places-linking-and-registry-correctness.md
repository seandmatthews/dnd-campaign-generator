# 79 — Fix `places.link()` orphan UUID / silent no-op and `places.py` registry bugs

**Status:** completed (2026-12-02)
**Priority:** P1 — `places.link()` silently splits sim-only places into orphan UUIDs and silently drops writes on pages without frontmatter
**Area:** `studio/places.py`, `studio/routers/places.py`, `studio/routers/simulation.py`, `studio/spine.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **`places.link()` mints orphan UUID for sim-only places (`studio/places.py:1087-1135`):**
   - When linking a sim-only provisional place (`group.get("lore") is None`, e.g., `place_id = "east-quay"`) to an existing lore page (`POST /api/campaign/{name}/places/east-quay/link` with `{"page": "East Quay"}`), the `else:` branch sets `minted = True` (line 1103). Line 1131 then mints a brand-new `place-<uuid>` instead of adopting `group["id"]` (`"east-quay"`), leaving the lore page and sim place permanently unlinked as two separate records.
2. **`places.link()` silently drops link changes on fallback write path (`studio/places.py:248-258, 1136-1144`):**
   - `changes = {"place_id": final_id}` (and optionally `"kind": "place"`) is never applied to `meta` before calling `_changed_page_text(raw, meta, body, changes, newline)`. Whenever `_set_frontmatter_scalars()` returns `None` (e.g., any hand-created page lacking a `---` frontmatter block), `_changed_page_text()` falls back to `_page_text(meta, body, newline)` using the **unchanged `meta`**, returning `200 OK {"linked": final_id}` while writing nothing to disk.
3. **`places.py` crashes, broken graceful degradation, and validation gaps (`studio/places.py:374, 584, 740-746, 797, 831, 1111, 1170, 1249, 1333, 1446, 1564`, `studio/routers/places.py:121, 151, 181`):**
   - `render_markdown()` (`line 1564`) evaluates `item['text'] or item.get('title')`, crashing with `KeyError: 'text'` whenever a pending `project_changes` proposal (which emits `"title"`, not `"text"`) touches the place.
   - `registry()` (`lines 374, 584`) calls `knowledge.load(name)` and `spine.load_state(name)` unguarded before `place_view()`'s `try/except`, defeating `section_errors` degradation and crashing both `GET /places` and `GET /places/{id}` with 422.
   - `_page_snapshot()` does not catch `UnicodeDecodeError`/`OSError` (500 on non-UTF-8/vanished pages).
   - `_faction_items()` (`lines 740-746`) emits duplicate faction rows when `include_descendants=True` and a faction touches two descendant places.
   - `_pending_items()` / `_forecast_items()` (`lines 797, 831`) join manifest `proposal_id`/`forecast_id` onto paths without bundle-ID validation.
   - `patch()` (`line 1249`) accepts directories (`"maps/"`, `"maps/cities"`) as `preferred_map` instead of requiring a file.
   - `routers/places.py` does not map `publication.PublicationError` to `publication_500`, and discards the `snapshot` outcome returned by `finalize_publication()`.
4. **Place ID >80-char mismatch (`studio/routers/simulation.py:277, 289, 323`, `studio/spine.py:395-396, 1143-1182`):**
   - `post_create_state` derives place IDs using unbounded `spine.slugify()`, whereas `spine.state_places()` and the engine's `store._place_id()` truncate at 80 characters via `spine.place_id()`. Creating a sandbox with a >80-char city/place name writes mismatched `faction.place` references.

## Proposal

1. In `places.link()`:
   - Set `minted = group["id"].startswith("page:")` in both branches (so sim-only places always adopt `group["id"]`).
   - Update `meta.update(changes)` before calling `_changed_page_text(raw, meta, body, changes, newline)`.
2. Fix `places.render_markdown()` line 1564 to use `item.get("text") or item.get("title") or ""`.
3. Wrap `knowledge.load(name)` and `spine.load_state(name)` inside `registry()` so corrupt optional files degrade into recorded errors instead of crashing `GET /places` / `GET /places/{id}`; catch `UnicodeDecodeError`/`OSError` in `_page_snapshot()` as `PlaceError` (422); deduplicate `_faction_items()` by faction ID; validate `proposal_id`/`forecast_id` before path join; require `target.is_file()` (or valid map entry) for `preferred_map`.
4. In `routers/places.py`, map `publication.PublicationError` via `publication_500` and include the `snapshot` dict in mutating responses.
5. In `routers/simulation.py:post_create_state`, use `spine.place_id(...)` instead of unbounded `spine.slugify(...)` for city/place IDs.

## Acceptance criteria

- [x] Linking a sim-only place (`east-quay`) to a lore page adopts `east-quay` (does not mint `place-<uuid>`) and joins them into one registry entry — pinned by `studio/tests/test_places.py::test_link_sim_only_place_adopts_sim_id`
- [x] Linking a frontmatter-less lore page writes `place_id` and `kind: place` to disk — pinned by `studio/tests/test_places.py::test_link_writes_frontmatter_on_plain_markdown_page`
- [x] `render_markdown()` succeeds with a pending `project_changes` item; `place_view()` degrades into `section_errors` on corrupt `knowledge.yaml`; `_faction_items()` deduplicates across descendants; `preferred_map` rejects directories — pinned by `studio/tests/test_places.py::test_places_degradation_markdown_dedup_and_preferred_map`
- [x] `post_create_state` with a >80-char city name produces matching city and `faction.place` IDs — pinned by `studio/tests/test_simulation.py::test_create_state_long_city_name_matches_place_id`

## Implementation notes (2026-12-02)

- `studio/places.py`:
  - Fixed `link()` to set `minted = group["id"].startswith("page:")` on the no-lore branch so sim-only places adopt `group["id"]` instead of minting an orphan `place-<uuid>`, and applied `meta.update(changes)` before calling `_changed_page_text()` so frontmatter-less pages persist `place_id` and `kind: place`.
  - Fixed `render_markdown()` to use `item.get("text") or item.get("title") or ""` for pending items.
  - Wrapped `spine.load_state(name)` and `knowledge.load(name)` in `registry()` (and `state.yaml` parsing in `place_view()`) so corrupt optional files degrade into `section_errors` and findings instead of crashing `GET /places` or `GET /places/{id}`.
  - Guarded `_page_snapshot()` against `OSError`/`UnicodeDecodeError` (`PlaceError`), deduplicated `_faction_items()` interest rows across descendants, validated `proposal_id`/`forecast_id` in `_pending_items()`/`_forecast_items()` before joining paths, and required `target.is_file()` for `preferred_map` in `patch()`.
- `studio/routers/places.py`:
  - Mapped `publication.PublicationError` via `publication_500` and attached `snapshot` from `finalize_publication()` on `post_link`, `patch_place`, and `post_association`.
- `studio/routers/simulation.py`:
  - Updated `post_create_state()` to derive place IDs with `spine.place_id(...)` (80-char cap) after validating non-empty `spine.slugify(...)`, matching `spine.state_places()` and the engine's `store._place_id()`.
- Verified with 44 passed tests across `studio/tests/test_places.py` and `studio/tests/test_simulation.py`.

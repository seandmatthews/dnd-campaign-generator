# 86 — Fix frontend broken workflows, error surfaces, URL/logtail bugs, and UX/a11y polish

**Status:** completed (2026-12-03)
**Priority:** P2 — `maps.js` erases its own `/geography` error panel; `sessions.js` `party_disclosure` cards cannot be resolved and desync on 409; damaged proposal/forecast bundles deadlock the UI
**Area:** `studio/static/js/maps.js`, `studio/static/js/sessions.js`, `studio/static/js/sim.js`, `studio/static/js/places.js`, `studio/static/js/knowledge.js`, `studio/static/js/world.js`, `studio/static/js/review.js`, `studio/static/js/logtail.js`, `studio/static/js/core.js`, `studio/static/style.css`, `studio/static/index.html`
**Found by:** adversarial review 2026-12-02

## Problem

1. **`maps.js` wipes its own `/geography` error panel (`maps.js:651-675`) & stale cached maps (`maps.js:9-23, 584`):**
   - On a non-404 `/geography` failure (e.g., 422 corrupt YAML), lines 655-656 append `S.errorPanel(...)` to `burgSlot`, and line 663 immediately clears `burgSlot.innerHTML = ''`, replacing the error with `"No geography yet"` and rendering an un-gated worldgen form.
   - Regenerated world/city/site map URLs carry no cache-buster query param.
2. **Sessions tab broken workflows (`sessions.js:175-182, 250, 357-362, 401-429, 490-545, 590-606`):**
   - Unresolved `party_disclosure` cards render `<strong>unresolved — pick a fact below</strong>` with **no fact picker** anywhere in the UI.
   - When `saveDraft()` succeeds (`PUT /drafts`, incrementing server `revision`) and `POST /prepare` then 409s (`awaiting review`), local `draft.revision`/`draft.suggestions`/`data-id`s are never updated from `saved`, so the next click hits a stale-revision 409 and kicks the user back to the session list.
   - Extract calls `pollJob()` directly instead of `runJob()` (no queue banner/Cancel/log tail; cancel records a red error). `ssn-open` shows a blank screen while loading and no `← All sessions` back button on error. Adding a suggestion to an empty draft leaves `<p class="muted">No suggestions yet…</p>` behind.
3. **Deadlocked recovery UI for damaged proposal & forecast bundles (`sim.js:739, 1008-1013, 1018, 1076-1080, 1961-1963`):**
   - When `GET /simulation/proposal` or `/simulation/forecast` returns `422` for a damaged bundle, the `.catch()` panels render no **Discard** button, deadlocking the campaign in the UI because the pending proposal 409-blocks all new staging.
4. **Error-surface, state, and honesty bugs across tabs:**
   - **Fresh-campaign 404 mishandling:** `knowledge.js:646-651` sets `simReadError` on `404` (showing a false `role="alert"` error instead of empty-state guidance, plus double-fetching `/disclosure`); `world.js:1167-1172` renders a red 404 alert for missing `/geography`.
   - **`places.js` (`83-89, 112-115, 198, 218-229, 262-308`):** Failed Link runs `side.textContent = ''`, destroying its own retry button; Suggested Joins stacks duplicate error panels; failed `preferred_map` leaves `<select>` on the unsaved option; `section_errors` are ignored; mentions/history truncate silently; lore body renders raw text instead of `S.md()`; all facts hardcode `pill-vis-dm`.
   - **Misleading gitless toast (`sim.js:966-970`, `review.js:64-68`):** Tells gitless installs (`snapshot.state === 'unavailable'`) to click a suppressed `"Retry snapshot"` button.
   - **`logtail.js:23-27`:** Uses `indexOf` instead of `lastIndexOf`, replaying duplicate lines whenever repeated text appears in the 40-line rotating window.
   - **`world.js:844`:** `<a href="/atlas">` omits `target="_blank" rel="noopener"`, navigating away from the SPA and killing active job watches.
   - **URL handling (`world.js:810-812`, `review.js:150`, `maps.js:197`, `core.js:723-726`):** `obsidian_uri` and `maps.js` links lack `^obsidian://` / `^/` scheme checks; `fileUrl()` fails to `encodeURIComponent` path segments (breaking `#`/`?`/`%` filenames).
   - **Other UI bugs:** `core.js:353-379` renders an empty `.queue-strip` for cancelled-only queues and a stray middot before running ETA; `world.js:297-299` discards unsaved style edits on dropdown switch; `knowledge.js:507-509, 527` leaves Briefing Markdown `href` stale; `armed()` (`knowledge.js:134-148`, `review.js:42-56`) leaves buttons stuck armed on quick failure; `core.js:1133` skips `if (ok)` after `refreshCampaigns`; `sim.js:1548` uses green `.success-panel` for `"Completion blocked:"` and leaves `+ New project` enabled with 0 factions; `maps.js:314-334`/`world.js:496` allow floats/out-of-range numbers.
5. **Accessibility, CSS & Markdown polish:**
   - Tabs lack `role="tablist"`/`role="tab"`/`aria-selected` (`index.html:29-48`); clickable `<tr>`/`<li>` rows lack `tabindex="0"`/`role="button"`/keyboard handlers (`world.js:169, 245, 1068`); modals lack focus traps, `Escape` handling (`newCampaignModal`), and focus restoration (`core.js:660-702, 876-931, 1061-1113`); global `Escape` closes `.search-panel` behind open modals.
   - `#toasts` covers `.search-head` close button (`style.css:107-122, 1173-1185`); `.data-table`/`.md-table` lack scroll wrappers and `.card` clips wide tables; `.result-link`/`.missing-targets`/`.name-results` lack spacing rules; `@media print` omits `.queue-strip`/`.setup-strip`/`.recovery-banners`.
   - `core.js:999, 1165` interpolate tab names into `querySelector` without `CSS.escape()`; `mdRowCells` splits `[[Target|Display]]` on raw `|`; `mdInline` styles inside `` `code` `` spans.

## Proposal

1. `maps.js`: keep `geoError` flag so line 663 does not overwrite `burgSlot`'s error panel and `worldGenForm` does not pretend geography is absent; append a cache-busting timestamp/version query param when refreshing map image URLs; add `step="1"` / `min`/`max` bounds on numeric inputs.
2. `sessions.js`: add a fact selector (`<select>` populated from campaign knowledge + new-fact suggestion options) on `party_disclosure` cards; update `draft.revision`, `draft.suggestions`, and card `data-id`s immediately from `saveDraft()`'s response before calling `/prepare`; route extract through `S.runJob()`; add loading indicator and Back button in `ssn-open`; remove empty-state paragraph when adding a suggestion.
3. `sim.js`: pass `pid` / `fid` into `proposalPanel` and `forecastPanel` error states and render a working **Discard** button on 422 damaged-bundle errors; fix `"Completion blocked:"` styling and disable `+ New project` when `factions.length === 0`.
4. Fix `knowledge.js` & `world.js` 404 handling (and deduplicate `/disclosure` fetch), `places.js` retry button / error clearing / `<select>` revert / `section_errors` / truncation indicator / `S.md()` / visibility pills, gitless toast gating (`state === 'failed'` only), `logtail.js` `lastIndexOf`, `world.js:844` `target="_blank" rel="noopener"`, URL scheme guards + segment-encoded `fileUrl`, queue-strip empty-bar/middot fixes, dirty-check on style switch, live Briefing Markdown href, and `armed()` timer/state cleanup.
5. Add ARIA tab roles, keyboard support on clickable rows, modal `Escape`/focus-trap/restore, fix `#toasts`/`.search-panel` overlap and table/pill CSS, use `CSS.escape`, and protect `[[...|...]]` / `` `code` `` in `core.js` Markdown rendering.

## Acceptance criteria

- [x] `maps.js` preserves the `/geography` error panel on 422/500 instead of wiping it with `"No geography yet"` — pinned by `studio/tests/js/test_maps_geo_error.cjs`
- [x] `sessions.js` renders a working fact picker for unresolved `party_disclosure` cards, updates local `draft.revision` after `saveDraft()` even if `/prepare` 409s, and uses `runJob()` for extract — pinned by `studio/tests/js/test_sessions_staging.cjs`
- [x] `sim.js` renders a working Discard button when `/simulation/proposal` or `/simulation/forecast` returns 422 — pinned by `studio/tests/js/test_damaged_bundle_discard.cjs`
- [x] `logtail.js` uses `lastIndexOf` (no duplicate replay on repeated lines); `core.js` `fileUrl()` encodes `#`/`?`/`%` segments and queue strip omits empty bars/stray middots — pinned by `studio/tests/js/test_logtail.cjs` and `test_core_banners.cjs`
- [x] `knowledge.js` treats 404 `/simulation` as empty state (not error), `places.js` preserves Link retry button and surfaces `section_errors`, and gitless `unavailable` snapshots never toast `"click Retry snapshot"` — pinned by `studio/tests/js/test_failure_honesty.cjs`

## Implementation notes (2026-12-03)

- `studio/static/js/maps.js`: kept `geoError` flag so 422/500 `/geography` errors preserve both `burgSlot` and `worldSlot` error panels instead of falling through to `"No geography yet"` or an un-gated worldgen form; added cache-busting query params on refreshed map URLs, strict leading-slash URL checks, and integer `step="1"`/`max` bounds on steering inputs.
- `studio/static/js/sessions.js`: added `<select class="ssn-disc-target">` fact picker for `party_disclosure` cards (active campaign facts + draft `knowledge_fact` suggestions); synced local `draft.revision`, `draft.suggestions`, and card `data-id`s immediately after `saveDraft()` so a subsequent 409 on `/prepare` never desyncs; routed extract through `S.runJob()` with log tail and queue cancel support; added loading state and Back button in `ssn-open`; removed `.ssn-empty-note` when adding cards.
- `studio/static/js/sim.js` & `review.js`: added Discard damaged proposal / forecast buttons on 422 load failures; stopped toasting `"use the Retry snapshot button"` for gitless `unavailable` snapshots; replaced green `.success-panel` on `"Completion blocked:"` with `.warning-panel`; disabled `+ New project` with 0 factions; enforced `^obsidian://` scheme check and clean timer disarming in `armed()`.
- `studio/static/js/knowledge.js`, `places.js`, `world.js`: treated 404 `/simulation` and `/geography` as empty states; deduplicated `/disclosure` fetch; synced Briefing Markdown `href` on input; preserved Link retry button, cleared stacked Suggested Joins errors, reverted `<select>` on failed `preferred_map` PATCH, surfaced `section_errors`, added truncation indicators, rendered lore body via `S.md()`, and matched visibility pill classes in `places.js`; added `target="_blank" rel="noopener"` on `/atlas`, dirty-check on style file switch, integer count validation, and keyboard support (`tabindex="0" role="button"` + Enter/Space) on clickable rows.
- `studio/static/js/logtail.js`, `core.js`, `index.html`, `style.css`: switched `logtail.js` to `lastIndexOf`; segment-encoded `fileUrl()`; fixed empty cancelled-only queue strip and stray middot before running ETA; protected `` `code` `` spans and `[[Target|Display]]` table pipes in `md()`; added modal focus trap/Escape/restore, ARIA tab roles, `CSS.escape()` on tab queries, `#toasts` bottom-right placement, `.table-scroll`/`.warning-panel` styling, and print-media hiding for strips/banners.
- Verified all 29 `studio/tests/js/test_*.cjs` suites pass.

# 85 — Fix frontend job-cancel success bug, double-submits, and cross-campaign races

**Status:** completed (2026-12-02)
**Priority:** P1 — cancelling a queued job makes all 7 callers treat cancel as success (wiping typed faction rows); double-clicks stack metered LLM modals; campaign switches overwrite live tabs and suppress backup warnings
**Area:** `studio/static/js/core.js`, `studio/static/js/sim.js`, `studio/static/js/world.js`, `studio/static/js/maps.js`, `studio/static/js/sessions.js`, `studio/static/js/knowledge.js`, `studio/static/js/places.js`, `studio/static/js/review.js`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Cancelling a queued job resolves `Studio.runJob()` as `null`, making all 7 callers run their success paths (`core.js:139-144`, `sim.js:556-565, 1126-1155, 1204-1218, 2198-2228`, `world.js:395-438, 640-683`, `maps.js:499-513, 537-543`):**
   - `core.js:143` catches `{ cancelled: true }` and executes `return null;`. None of the 7 callers check `if (result === null) return;`:
     - `sim.js:564` (`runDesign`) calls `applyDesign(null, null)` → `setFactionRows(undefined)` → **destroys all faction rows the DM manually typed**.
     - `world.js:402-437, 646-683` clear durable failed-run errors and render green `.success-panel` claiming `? entries staged to Review` / `? page drafts staged to Review`.
     - `sim.js:1134-1155, 1215-1218, 2209-2228` and `maps.js:509-513, 540-542` toast false green success and jump tabs.
2. **Double-submit & stacked confirmation modals on metered LLM calls and mutations (`sim.js:526-574, 1580-1603, 2188-2201`, `maps.js:450-466`, `world.js:382-395, 492-501, 623-640`, `sessions.js:366-396, 490-545`, `knowledge.js:106-123`, `core.js:1091-1110`):**
   - `Propose week`, `Suggest options`, `Generate backstory`, `Suggest names`, and `Write missing pages` do not disable their trigger button *before* `await S.confirmRun(...)`, allowing double-click/Enter to stack multiple `.modal-overlay` dialogs and launch duplicate paid LLM calls.
   - `Design the sandbox` / `Regenerate` (`sim.js:526-574`, 10+ min metered LLM pass) has **no `confirmRun()` dialog at all** and leaves `regenBtn` enabled while running.
   - `sessions.js`, `sim.js:1580` (`prepareProjectOp`), `knowledge.js:106` (`supersedeForm`), and `core.js:1091` (`newCampaignModal`) never disable buttons while async calls are in flight.
3. **Systemic cross-campaign & intra-tab race conditions (`core.js:393-407, 423-494, 990-1011, 1122-1127, 1215-1217`, `sim.js:15, 1851-1863, 1923, 1929-1939, 2039-2049, 2212`, `world.js:439`, `review.js:258-271`, `knowledge.js:504-526, 549-560`, `maps.js:510, 542`, `places.js:82, 111, 227`, `sessions.js:392, 422, 522, 629`):**
   - `showTab()` lacks a render generation token: a slow failing Campaign A fetch wipes Campaign B's rendered tab.
   - `pollQueueStrip()` does not check `state.campaign === camp` on resolution (and campaign switch never clears `.queue-strip`), showing Campaign A's queue on Campaign B.
   - `rerenderIfCurrent(tab)` ignores `campaign`, re-rendering Campaign B and wiping unsaved edits when Campaign A's job finishes.
   - Late `snapshotBanner()` calls from Campaign A fetch `campUrl('')` (now Campaign B!) and stamp Campaign B's one-time `localStorage['campaign-studio.gitless-notice.<campB>']` into a detached DOM node, permanently suppressing Campaign B's backup warning.
   - Module-level `projectIndex` (`sim.js:15`) is never cleared on campaign switch; `lastHeld`, `backstoryFailure`, and `PREP_STORE_KEY` are unscoped across campaigns; `loadChronicle()` and `briefingPanel.load()` allow out-of-order responses to overwrite newer selections; and 12+ call sites call `showTab()` unconditionally, yanking the user away from unsaved edits.

## Proposal

1. `core.js:runJob()`:
   - Reject with `{ cancelled: true }` (or return a structured non-null result / require `onDone` callback skipped on cancel) and guard every caller (`sim.js`, `world.js`, `maps.js`) so cancelled jobs never run success UI or `applyDesign()`.
2. Double-submit & confirmation gates:
   - Disable the triggering button *before* `await S.confirmRun(...)` (re-enabling in `finally` on cancel/error) in all metered LLM flows, add `confirmRun()` (and disable both `designBtn` and `regenBtn`) on `Design the sandbox`, and disable in-flight submit buttons in `sessions.js`, `sim.js:prepareProjectOp`, `knowledge.js:supersedeForm`, and `core.js:newCampaignModal`.
3. Campaign & render-generation isolation:
   - Add a monotonic render token per tab in `showTab()` so stale renders/errors never mutate the DOM after a newer switch.
   - Capture `const camp = S.state.campaign;` before every async call; pass `camp` into `rerenderIfCurrent(tab, camp)`, `snapshotBanner(camp)`, `pollQueueStrip()`, and replace unconditional `showTab()` refreshes after async work with `rerenderIfCurrent(tab, camp)`.
   - Clear `.queue-strip` and re-poll immediately on campaign change; clear `projectIndex` on every `sim` render (or key by `${camp}:${pid}`); scope `lastHeld`, `backstoryFailure`, and `PREP_STORE_KEY` by campaign name; add request counters to `loadChronicle()` and `briefingPanel.load()`.

## Acceptance criteria

- [x] Cancelling a queued `design`, `backstory`, `missingPages`, `goals`, `forecast`, `week`, or `maps` job never calls `applyDesign()`, never shows a green success banner/toast, and preserves typed faction rows — pinned by `studio/tests/js/test_job_cancel_honesty.cjs`
- [x] Double-clicking metered LLM buttons never opens stacked `.modal-overlay` dialogs; `Design the sandbox` gates behind `confirmRun()` — pinned by `studio/tests/js/test_double_submit_and_confirm.cjs`
- [x] Switching campaigns mid-fetch never lets Campaign A's error, queue strip, `rerenderIfCurrent`, `projectIndex`, or `gitlessNotice` overwrite or suppress Campaign B's state — pinned by `studio/tests/js/test_campaign_switch_races.cjs`

## Implementation notes (2026-12-02)

- `studio/static/js/core.js`: `runJob()` now re-throws `{ cancelled: true }` instead of returning `null`, after logging cancellation and showing the info toast; `campUrl(suffix, camp)` accepts an explicit captured campaign; `pollQueueStrip()` sequences requests per campaign and `resetQueueStrip()` clears `.queue-strip` immediately on campaign switch; `snapshotBanner(forCamp)` captures the campaign, checks `Studio.state.campaign === camp` before stamping `gitlessNotice(camp)`; `showTab()` uses a monotonic `renderSeq` guard on `.catch()`; `rerenderIfCurrent(name, camp)` checks `Studio.state.campaign === camp`; `newCampaignModal()` disables `[data-act="create"]` while in flight.
- `studio/static/js/sim.js`: `runDesign()` gates behind `confirmRun()` and disables both `designBtn` and `regenBtn`; `Propose week` disables before `confirmRun()`; `prepareProjectOp()` disables its trigger button across confirm + POST; `S.tabs.sim` clears `projectIndex` and `simFactionsCache` on render, passes `camp` to `snapshotBanner(camp)`, scopes `lastHeld` by campaign, guards `projectsPanel` / `loadChronicle` / `loadView` against stale responses, and passes `camp` to `rerenderIfCurrent('sim', camp)`.
- `studio/static/js/world.js`, `maps.js`, `sessions.js`, `knowledge.js`, `places.js`, `review.js`: disabled metered/mutation buttons before `confirmRun()` / POST; guarded `.then()` and `.catch()` on cancelled jobs (`err.cancelled`) and campaign switches; scoped `backstoryFailures` and `PREP_STORE_KEY` per campaign; added monotonic `loadSeq` to `briefingPanel.load()`; replaced unconditional `showTab()` refreshes with `rerenderIfCurrent(tab, camp)`.
- Pinned with `studio/tests/js/test_job_cancel_honesty.cjs`, `studio/tests/js/test_double_submit_and_confirm.cjs`, and `studio/tests/js/test_campaign_switch_races.cjs`; all 24 Studio JS unit test suites pass.

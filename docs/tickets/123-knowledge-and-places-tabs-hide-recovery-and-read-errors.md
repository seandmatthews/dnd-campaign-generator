# 123 — Recovery banners live in two tabs, and the supersede form misreports a failed read

**Status:** proposed
**Priority:** P2 — the Knowledge and Places tabs write through the publication path but show no conflict or snapshot-recovery UI, and the supersede form says "No factions — create the simulation first" when the truth is "the read failed"
**Area:** `studio/static/js/core.js`, `studio/static/index.html`, `studio/static/js/sim.js`, `studio/static/js/review.js`, `studio/static/js/knowledge.js`, `studio/API.md`, `studio/tests/js/minidom.cjs`, `studio/tests/js/test_core_banners.cjs`, `studio/tests/js/test_campaign_switch_races.cjs`, `studio/tests/js/test_failure_honesty.cjs`, `studio/tests/test_api_doc.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

### 1. Only Simulation and Review render the recovery banners

`Studio.snapshotBanner` (`studio/static/js/core.js:457`) builds the
conflict banner (Apply / Keep my edits), the snapshot-retry banner and
the git-less notice from `GET /api/campaign/{name}`. It has exactly two
callers: `sim.js:2044` and `review.js:287`. Yet Knowledge and Places write
through the publication path — every writer calls `ensure_publishable_409`
and closes with a snapshot (`studio/routers/knowledge.py:114, 120, 155,
160, 197, 277, 289`; `studio/routers/places.py:117, 127, 150, 162, 186,
197`) — and both discard the `snapshot` in each response (e.g.
`knowledge.js:48-51`, `places.js:82-95, 250-257`).

Parked on a conflict, a write there answers 409 "recovery conflict for
this campaign — …; resolve it first (transactions: …; affected: …)"
(`studio/publication.py:404-408`): no tab named, no control. A write
whose snapshot failed gets its ordinary green toast and nothing else.
The controls exist — one tab over, unannounced. Ticket 118 puts the same
gate in front of the map and lore staging jobs, so Maps and World
Building will answer the same 409 with the same nothing on screen.

### 2. The supersede form diagnoses a failed read as an empty simulation

`S.tabs.knowledge` separates a failed `/simulation` read from a missing
one (`knowledge.js:701-708`) and `visibilityFields` carries the honest
copy for it (`knowledge.js:195-200`). The record form gets it
(`knowledge.js:340`); the supersede form does not: `supersedeForm` omits
the argument (`knowledge.js:243`) and nothing forwards it —
`factCard(f, revealedIds, factions)` (`:413, :418`) → `factActions`
(`:273`) → `supersedeForm(fact, factions)` (`:113`). After a 500 on
`/simulation`, "specific factions" in Supersede… reads "No factions —
create the simulation first." while the record form above says the
simulation could not be read.

## Proposal

1. **Move the banners into the app shell, owned by core.js.**
   - `index.html`: a static empty `<div id="recovery-host"></div>` right
     after `</header>` (the queue strip inserts itself after the header on
     each poll, `core.js:394-395`, so it stays above); mirror it in
     `newPage()` (`studio/tests/js/minidom.cjs`).
   - `Studio.renderRecovery()`: reads the selected campaign, awaits
     `snapshotBanner(camp)` (unchanged and still exported —
     `test_core_banners.cjs` pins its rendering), replaces the host's
     children, and skips the replace when the markup is unchanged.
   - Called from `init()` once `refreshCampaigns` succeeds, from the
     campaign-select handler beside `closeSearch(); resetQueueStrip();
     pollQueueStrip();` (`core.js:1227-1229`), from `showTab()` on every
     tab render, and from `api()` after any non-GET call settles (coalesced
     on a 0 ms timer — one refresh per burst of writes).
   - Drop the per-tab calls (`sim.js:2044-2046`, `review.js:287-289`).

   Why the shell rather than two more per-tab calls: the banner is
   campaign state, not tab content. `showTab` empties `.tab-section` on
   every render (`core.js:1096`), so anything inside a tab is there only
   while that tab's renderer keeps putting it back — and of seven tabs,
   the five that never called it include the two that write through the
   publication path. One owner in core.js cannot be omitted by the next
   tab or the next write route. No new polling: conflicts and failed
   snapshots arise around writes and restarts, which these hooks cover.
2. **Thread the read error through:** `factActions`, `factCard` and
   `supersedeForm` take `simReadError`; `factsPanel` passes it at
   `knowledge.js:413, 418`; `supersedeForm` forwards it to
   `visibilityFields` (`knowledge.js:243`).
3. **Doc:** `studio/API.md` L989-990 and L997-1000 credit the Simulation
   and Review tabs with rendering `Studio.snapshotBanner()`; say instead
   that the recovery banners render on every tab.

Out of scope: a recovery endpoint or polling; the 409 copy in
`publication.ensure_publishable`.

## Acceptance criteria

- [ ] With a conflict on the summary, the banner with both buttons renders in the shell on the Knowledge and Places tabs, outside every `.tab-section` — pinned by `studio/tests/js/test_core_banners.cjs` ("the shell recovery host renders a conflict banner on Knowledge and Places")
- [ ] A write answered by the recovery 409 — or whose snapshot is `failed` — brings the matching banner up at once — pinned by `studio/tests/js/test_core_banners.cjs` ("a write's 409 or failed snapshot refreshes the shell banners")
- [ ] A campaign switch clears the host at once, a late answer from the old campaign renders nothing, and Simulation renders one banner, in the shell — pinned by `studio/tests/js/test_campaign_switch_races.cjs` ("a campaign switch clears the shell banners; a late answer renders nothing") and `studio/tests/js/test_core_banners.cjs` ("the Simulation tab renders one banner, in the shell")
- [ ] After a failed `/simulation` read the supersede form names the failure and the server reason; a 404 still shows the fresh-campaign guidance — pinned by `studio/tests/js/test_failure_honesty.cjs` ("a failed /simulation read reaches the supersede form, not No factions")
- [ ] `studio/API.md` names the shell as the renderer on every tab — pinned by `studio/tests/test_api_doc.py::test_recovery_banners_are_documented_as_app_shell`
- [ ] Manual click-through (WORKFLOW.md), on a scratch campaign: record one fact (it writes `<campaign>/.studio-transactions/<tx>/manifest.json`), hand-edit that manifest to `"status": "conflict"` with a `conflicts` list — the summary re-reads it (`studio/publication.py:342-366`) — then open Knowledge and Places: the banner sits above the tab and a Record answers 409 beneath it; Keep my edits clears it. Hold `simulation/state.yaml` open with `FileShare.None` from a PowerShell window, reload, open Supersede… → "specific factions": the read failure, not "No factions".

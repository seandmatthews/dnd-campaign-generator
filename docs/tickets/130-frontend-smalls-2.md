# 130 — Frontend smalls 2: empty-submit silence, stale header chrome, in-flight guards, and five smaller pins

**Status:** proposed
**Priority:** P3 — polish: two forms fail silently on an empty field, New campaign leaves the old campaign's search results open, a select and a button lack in-flight guards, the queue strip is rebuilt every 5 s, Help omits two tabs, retired facts still offer Reconcile, and one latent URL double-encoding is cleaned up
**Area:** `studio/static/js/maps.js`, `world.js`, `core.js`, `places.js`, `sessions.js`, `knowledge.js`; `studio/tests/js/test_maps_burg_form.cjs`, `test_world_tab.cjs`, `test_campaign_switch_races.cjs`, `test_double_submit_and_confirm.cjs`, `test_core_banners.cjs`, `test_campaign_select_order.cjs`, `test_failure_honesty.cjs`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

1. **Empty submit is silent.** `siteForm` (`maps.js:168, 225`: `if (!nm || btn.disabled) return;`) and `nameHelperCard` (`world.js:504, 541`) carry no `required` attribute and no message. Their siblings toast (`maps.js:477-479`, and `maps.js:514-518`, whose comment names this "the silent-failure class").
2. **New campaign leaves stale chrome.** The modal's success path (`core.js:1198-1203`) and its `onCreated` callback (`core.js:1236-1240`) never call `closeSearch()` or `resetQueueStrip()`; the campaign select does (`core.js:1227-1229`). The strip self-heals on the next 5 s poll; the search panel does not.
3. **Preferred-map select is live during its PATCH.** `detailPanel`'s change handler (`places.js:246-266`) never disables the `<select>`. The server's `campaign_lock_nowait` (`studio/routers/places.py:149`) makes an overlap a loud 409, but a quick second choice stacks requests and fails confusingly.
4. **Preset publish does not disable the scene button.** `tableCard`'s publish-presets handler disables only `publishBtn` (`world.js:1001-1026`); the scenes handler disables both (`world.js:1028-1030`). Its follow-up `S.campUrl('/table-setup/status')` (`world.js:1012`) also reads the campaign after the `await`. The POST URL (`:1006`) is built before it, so only that read can cross campaigns — into a node the campaign switch has already detached (`world.js:1013`).
5. **Opening a session does not capture the campaign.** The `.ssn-open` handler (`sessions.js:692-702`) awaits `camp() + 'simulation'` with no `campName` and no guard, unlike every other handler (`sessions.js:407/415, 436, 461, 580, 730`); `sessionDetail` re-reads the campaign at `:298`. Low impact — the switch re-renders the tab (`core.js:1230`) and detaches the node — but it still fires read-only GETs against the new campaign.
6. **Fallback image URLs double-encode (latent).** `citySvgUrl` (`maps.js:25`) and `siteImgUrl` (`maps.js:32`) pass `encodeURIComponent(slug)` into `S.fileUrl`, which encodes each segment again (`core.js:807-811`): `a b` → `a%2520b`. Unreachable today: slugs come from `spine.slugify` (`[^a-z0-9]+` → `-`, `studio/spine.py:411-412`; `studio/routers/maps.py:656, 981`), where the encoding is a no-op, and the server supplies `svg`/`png` URLs (`routers/maps.py:555, 685, 1113`).
7. **The queue strip is rebuilt every poll.** `renderQueueStrip` (`core.js:370-396`) removes the old `<div class="queue-strip" role="status">` and inserts a new one on every 5 s tick (`core.js:1286`), changed or not.
8. **Help omits two tabs.** `helpModal` (`core.js:978-984`) lists Maps, World Building, Agent Simulation, Knowledge, Review; `studio/static/index.html:30-36` carries seven — Sessions and Places are missing.
9. **Reconcile on retired facts.** `factActions` offers Reconcile for any stale fact with a source (`knowledge.js:83`), superseded included, while Reveal, Revoke and Supersede gate on `current` (`:38, :61, :105`). The server does not refuse either (`studio/knowledge.py:87-99, 449-464`), so the click re-stamps `source_revision` and `approved` on a retired record and takes a snapshot.

## Proposal

1. Toast and return, matching the siblings: `S.toast('Name the scene first — the form needs a name.', 'error')` in `siteForm`; `S.toast('Name a culture first — the helper draws from a culture's seed list.', 'error')` in `nameHelperCard`.
2. In the `onCreated` callback: `closeSearch()` first, then — once `refreshCampaigns(created.name)` resolves — `resetQueueStrip(); pollQueueStrip();` before `showTab`. The strip must reset after the campaign has actually switched.
3. `select.disabled = true` before the PATCH; in `finally`, re-enable only if the select is still connected (a success re-renders the detail).
4. In the publish-presets handler: disable `scenesBtn` beside `publishBtn`; capture `const camp = S.state.campaign` at click and read the follow-up status with `S.campUrl('/table-setup/status', camp)`; in `finally`, `publishBtn.disabled = !companionFound; syncScenesBtn();`.
5. `const campName = S.state.campaign; const base = camp();` then `if (S.state.campaign !== campName) return;` after the await — the pattern of `sessions.js:407-418`.
6. Pass the raw slug to `S.fileUrl`; it encodes once.
7. Build the strip markup first and leave the existing node alone when its `innerHTML` is unchanged.
8. Add the two entries in tab order: **Sessions** — fold a real session's notes into reviewed changes, staged as one proposal; **Places** — the place-centered view: what is here, what changed, what needs attention.
9. `if (current && fact.stale && fact.source_file)`.

Out of scope: a server-side refusal of reconcile on superseded facts (an `studio/API.md` contract change); dirty-tracking of card edits (ticket 122); finding 4's campaign capture goes no further than the one captured variable — the POST URL is already built before the `await`, so the write itself cannot cross campaigns.

## Acceptance criteria

- [ ] Finding 1 — pinned by `studio/tests/js/test_maps_burg_form.cjs` ("an empty scene name toasts and sends no job") and `studio/tests/js/test_world_tab.cjs` ("an empty culture submit toasts, opens no spend modal, sends no POST")
- [ ] Finding 2 — pinned by `studio/tests/js/test_campaign_switch_races.cjs` ("creating a campaign closes the search panel and resets the queue strip once the new campaign is selected")
- [ ] Finding 3 — pinned by `studio/tests/js/test_double_submit_and_confirm.cjs` ("the preferred-map select is disabled while its PATCH is in flight and re-enabled on failure")
- [ ] Finding 4 — pinned by `studio/tests/js/test_world_tab.cjs` ("Install the ICRPG preset disables the scene button while in flight; both settle back to their gates")
- [ ] Finding 5 — pinned by `studio/tests/js/test_campaign_switch_races.cjs` ("a late /simulation answer after a campaign switch never fetches another campaign's session")
- [ ] Finding 6 — pinned by `studio/tests/js/test_maps_burg_form.cjs` ("fallback city and scene image URLs encode the slug exactly once")
- [ ] Finding 7 — pinned by `studio/tests/js/test_core_banners.cjs` ("an unchanged jobs snapshot keeps the same queue-strip node")
- [ ] Finding 8 — pinned by `studio/tests/js/test_campaign_select_order.cjs` ("Help names all seven tabs, Sessions and Places included")
- [ ] Finding 9 — pinned by `studio/tests/js/test_failure_honesty.cjs` ("a superseded stale fact offers no Reconcile button; a current stale fact still does")
- [ ] Manual click-through (WORKFLOW.md), one pass: submit both forms empty (a toast each); run a header search, then + New (the panel closes, no stale strip); switch a place's preferred map twice in a row; click Install the ICRPG preset with a site present (the scene button greys out; both return to their gates); let the queue strip sit through two polls during a running job; open Help.

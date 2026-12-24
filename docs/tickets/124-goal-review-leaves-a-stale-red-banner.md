# 124 — A clean no-op goal review leaves the stale "last goal review failed" note on screen

**Status:** proposed
**Priority:** P2 — after one failed run, a clean "No goal updates proposed" leaves the red failed-run note above the green box, and that note's own copy promises "a finished run clears this note"
**Area:** `studio/static/js/sim.js`, `studio/tests/js/test_failure_honesty.cjs`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`goalsCard` (`studio/static/js/sim.js:1175`) lays out, in this order:

    '<div class="section-error-slot"></div>' +          // :1192
    '<pre class="log-tail hidden goals-log"></pre>' +
    '<div class="goals-error"></div>' +                 // :1194

and wires the slot to the campaign-jobs snapshot's `last_finished`
record (`sim.js:1203-1204` → `Studio.wireSectionError`, `core.js:956`).
When the last goal review failed, that slot holds a red note whose copy
ends "run the form again — a finished run clears this note."
(`core.js:924-936`).

The next run's three outcomes are handled at `sim.js:1225-1247`. Auto-accept
and staged re-render the tab (`:1231`, `:1235`), which re-reads the jobs
snapshot. The clean no-op branch does not:

    } else {                                           // :1236
      errBox.innerHTML = '';                           // .goals-error only
      errBox.appendChild(S.el('<div class="success-panel">No goal updates proposed — ...

The slot is never touched, so the DM reads "The last goal review failed."
directly above "No goal updates proposed" until they navigate away and
back. The note's promise is false on exactly the path that should redeem
it.

## Proposal

At the top of the `.then((result) => …)` handler — after the existing
`if (!result) return;` (`sim.js:1226`) and before the three branches — clear
the slot: `S.renderSectionError(card.querySelector('.section-error-slot'),
null, 'goal review')` (it empties the slot whenever the record is not an
error — `core.js:926-927`). A done job is what the server now records as
`last_finished['goal-review']`, so this is the state a re-render would
show, applied in place. The clear must stay inside the `.then`:
`runJob` rethrows on a failed or cancelled run (`core.js:146-161`), so a
failed or cancelled run never reaches it and clears nothing.

Out of scope: `forecastCard` and the week-run panel (both re-render on
completion — `sim.js:1311`); the note's copy, which becomes true.

## Acceptance criteria

- [ ] With a failed run on record, a clean no-op goal review removes the red note in place and keeps the green "No goal updates proposed" box, with no tab re-render (the button node survives) — pinned by `studio/tests/js/test_failure_honesty.cjs` ("a clean no-op goal review clears the stale failed-run note in place")
- [ ] A failed second run keeps the note, and a cancelled one leaves the slot untouched — pinned by `studio/tests/js/test_failure_honesty.cjs` ("a failed or cancelled goal review never clears the note")
- [ ] Manual click-through (WORKFLOW.md): with a failed goal review in the jobs snapshot, open Agent Simulation, run Propose goal updates to a result that proposes nothing — one green box, no red note above it; navigate away and back: still clean.

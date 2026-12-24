# 105 — Project "Edit terms" wipes completion effects 2–4 and the proposal cannot show it

**Status:** proposed
**Priority:** P1 — editing any term of a project that carries 2–4 preapproved completion effects silently deletes effects 2–4 from canon at accept, and the staged proposal shows no field-level change; in the same file, project cards never render "On completion:"
**Area:** `studio/static/js/sim.js`, `studio/API.md`, `studio/tests/js/test_project_terms.cjs` (new), `studio/tests/test_projects.py`, `studio/tests/test_api_doc.py`, `agentic-simulator/tests/test_projects.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

### 1. "Edit terms" replaces the whole completion mapping with what one form row holds

`projectFormPanel` (`studio/static/js/sim.js:1768`) loads only the first
effect — `const eff = ((old.completion || {}).effects || [])[0] || {};`
(`sim.js:1781`) — and rebuilds the completion from that row
(`sim.js:1892-1903`): `completion.effects = [effRec]` when an effect is
chosen, no `effects` key on "none", sent as `set: {..., completion:
completion}` (`sim.js:1907-1910`). The engine allows four
(`COMPLETION_EFFECT_CAP = 4`, `agentic-simulator/src/projects.py:94`) and
`_op_edit` replaces the key wholesale (`projects.py:932, 941`). Run in
memory on a two-effect project: `set.completion = {text}` leaves
`after.completion.effects == []`; one edited effect leaves one survivor
with its `slot` re-minted (`projects.py:304`); no finding either time, so
prepare answers 200 and accept publishes the loss. The studio form authors
at most one effect, so a project with several comes only from the engine
CLI or a hand-edited `state.yaml` (both documented DM paths,
`agentic-simulator/AGENTS.md`) — and for those every term edit, a title
change included, is a silent wipe.

### 2. The proposal panel cannot show the loss

The `project_changes` branch renders `projectsBody() + goalsFindings()` and
never `diffRows(diff)` (`sim.js:898-902`); `projectsBody` prints only each
op's `op`, `project_id`, `reason` (`sim.js:836-849`). The server diff is no
fallback: `diff_states` compares six scalar fields and then `completion.text`
alone (`studio/proposals.py:428-435`). The full mapping is on the bundle —
every edit op in `changes` carries `before`/`after` for each editable field
(`projects.py:939-945`; `studio/routers/simulation.py:900, 923`) — and with
`changes` empty the panel says "read the diff below" above no diff.

### 3. Project cards never render "On completion:"

`projectCard` tests `project.completion_text` (`sim.js:1641-1643`). The
route returns the engine's `--report` unchanged
(`studio/routers/simulation.py:779-815`) — `copy.deepcopy(project)` plus
`requirements_met` and `progress_label` (`projects.py:951-973`) — so each
item carries `completion: {text, effects}` (`projects.py:229`).
`completion_text` exists only on the fog-of-war `owner_view` (`projects.py:467`).

## Proposal

1. **Edit form carries untouched effects through.** Pure helper on `S`
   (the `S.proposalAcceptMsg` pattern): `S.projectEditCompletion(old,
   form)`, `form` being what the row reads today. It copies
   `old.completion.effects`, rewrites entry 0 only — keeping its `slot`,
   so the engine does not re-mint it — drops entry 0 alone on "none", and
   returns `{text, effects}`. The form lists the carried-through effects
   read-only under the row ("Kept unchanged: …").
2. **Proposal panel renders `changes[].before/after`.** Pure
   `S.projectChangeRows(changes)`: for an edit, one row per differing
   field (order-insensitive deep compare — the engine rebuilds
   `requirements`/`known_to`, so key order must not read as a change),
   `completion` expanded to its text plus one line per effect slot marked
   kept / added / removed; for a create, the completion text and each
   effect; for pause / resume / abandon, `from_status → to_status`.
   `projectsBody` renders them per operation. Empty `changes` now reads:
   "No operation details were recorded in this bundle — do not accept
   blind; discard it and stage the operations again."
3. **Card reads the real key:** `(project.completion || {}).text`, as the
   edit form already does (`sim.js:1829`).
4. **Doc:** `studio/API.md` L482-485 states the per-project shape and
   L427-428 that edit ops in `changes` carry `before`/`after`.

Both helpers are exposed because minidom does not bubble clicks to the
document-level `.p-edit` listener (`sim.js:1709-1741`).

Out of scope: `_op_edit`'s whole-key replace (the documented prepare
contract, `studio/API.md` L489-498 — a server-side refusal of a shrinking
effect list would change that API and needs a ruling); a multi-effect
editor; `diff_states` reporting effects (only an edit changes them, and
`changes` already carries the full mapping).

## Acceptance criteria

- [ ] A project card renders "On completion:" from `completion.text`, with no `completion_text` key in the payload — pinned by `studio/tests/js/test_project_terms.cjs` ("a project card renders On completion from completion.text"); its fixture is the report shape pinned by `studio/tests/test_projects.py::test_project_report_carries_completion_text_and_effects` (the real engine report through `GET .../simulation/projects`)
- [ ] The engine semantic the form works around is pinned: an edit replaces `completion` wholesale with no finding, a passed `slot` survives — pinned by `agentic-simulator/tests/test_projects.py::test_edit_replaces_the_whole_completion_and_keeps_a_passed_slot`
- [ ] The builder keeps effects 2..N and entry 0's slot; "none" drops only entry 0 — pinned by `studio/tests/js/test_project_terms.cjs` ("the edit builder keeps effects 2..N and the first effect's slot")
- [ ] A staged edit on a two-effect project carries full before/after: `GET .../simulation/proposal` → `changes[0].before.completion.effects` has two — pinned by `studio/tests/test_projects.py::test_pending_edit_carries_full_completion_before_and_after`
- [ ] A `project_changes` proposal lists before/after per operation, names a removed effect by slot, never says "read the diff below" — pinned by `studio/tests/js/test_project_terms.cjs` ("a project_changes proposal lists before/after per operation and names dropped effects")
- [ ] `studio/API.md` names the completion shape and the `changes` before/after — pinned by `studio/tests/test_api_doc.py::test_projects_doc_names_the_completion_shape`
- [ ] Manual click-through (WORKFLOW.md): author a two-effect project with the engine CLI, open Agent Simulation — the card shows "On completion:" — Edit terms, change only the title, stage: the proposal lists `title` alone and both effects kept; accept; `GET .../simulation/projects` still carries both.

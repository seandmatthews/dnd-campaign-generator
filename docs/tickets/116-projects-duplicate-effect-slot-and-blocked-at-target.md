# 116 — a duplicate effect `slot` blocks completion forever, and an at-target project is invisible to the model

**Status:** proposed
**Priority:** P2 — one project can never complete, and one wastes a provider call every week it is worked
**Area:** `agentic-simulator/src/projects.py`, `agentic-simulator/src/llm.py`, `agentic-simulator/agents/faction.md`, `agentic-simulator/tests/test_projects.py`, `agentic-simulator/tests/test_llm.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

**1. Duplicate `slot` — loud, permanent.** `_normalize_completion`
keeps or mints each slot with no uniqueness check (`projects.py:304`):

    rec = {"slot": str(eff.get("slot") or "").strip() or _new_id(), …

`completion_pass` builds the effect id from it (`:676`,
`{"id": f"{pid}:{eff.get('slot') or f'slot-{idx}'}", **eff}`), so two
effects sharing a slot share an id; `effects.apply_effects`
(`effects.py:377-386`) refuses the duplicated id and `:716-723` records
"completion refused at apply time" under the comment "unreachable barring
a validation gap". Reproduced at `def5101`: a completion with two effects
both `slot: reward` → `normalize_project` findings `[]`,
`find_state_issues` `[]`, `validate_state` clean; then at target, weeks
4, 5 and 6 each return `completions=[]` and
`blocked=["ferry: completion refused at apply time: effect id
'ferry:reward' appears 2 times in this batch…"]`, status still active,
resources unchanged. Only a hand-written `slot:` reaches it — the studio
sets none.

**2. At target — silent, weekly.** `owner_view` (`projects.py:452-472`)
emits `status`, `progress`, `target`, `requirements_met` and no at-target
or blocked flag; `llm._validate_project_action` (`llm.py:474-489`)
refuses only a non-active project and unmet requirements. The template
calls `work_project` "usually your best week" (`agents/faction.md:36-40`),
so the model picks it and only the state-truth backstop refuses it:
`projects.validate_action` (`:542-545`, "already at target") →
`tick.py:293-297` `HOLDS (project action refused: …)`. Reproduced: an
active 4/4 project with a stale `expected_before` (blocked) →
`owner_view` shows `active 4 4 requirements_met=True`; validation raises
no `ValueError`, so the correction retry is never used; the call is
spent and the faction holds.

## Proposal

1. `_normalize_completion`: after the effect loop collect
   `slots = [rec["slot"] for rec in effects_out]`; any slot occurring
   more than once appends `"completion effects repeat slot(s) 'reward', …
   — each effect needs its own stable slot id"` and returns
   `({}, findings)` like every other finding. That refuses it at
   `create`/`edit`, and `find_state_issues` (`:397-399`, the same
   normalizer) reports it for a persisted record, so `tick.run_live`
   exits 2 before any spend. `completion_pass` is unchanged; its
   refusal becomes unreachable.
2. Show the model the wall, refuse before the retry:
   - `owner_view`: when `progress >= target`, `out["at_target"] = True`.
     No `completion_blocked` text — it describes mechanics, which are
     DM information.
   - `llm._validate_project_action`, work branch, after the status
     check: `if proj.get("at_target"): raise ValueError(f"your project
     {pid!r} is already at target — nothing to work toward; propose an
     ordinary action")`. `propose` then spends its one correction retry
     and the faction gets an ordinary week.
   - `agents/faction.md` item 5 gains one sentence: an entry with
     `at_target: true` has no work left — propose an ordinary action.
3. Out of scope: auto-completing or unblocking; the DM report;
   `activation_overrides` (`:508-509` already skips at-target projects).
   Related: 105 (the studio "Edit terms" form that drops effects 2–4)
   reaches the same `edit` path; neither fix depends on the other.
   New tests join their files' `__main__` runner lists.

## Acceptance criteria

- [ ] A repeated slot is refused at authoring, reported by the state
      gate, and stops `tick.run_live` before any spend — pinned by
      `agentic-simulator/tests/test_projects.py::test_duplicate_completion_effect_slots_are_refused_at_authoring`
- [ ] `owner_view` marks a project at target and leaks no
      `completion_blocked` text — pinned by
      `agentic-simulator/tests/test_projects.py::test_owner_view_marks_a_project_at_target`
- [ ] `work_project` on an at-target project is refused inside `propose`
      and the correction retry yields an ordinary action, no HOLD —
      pinned by `agentic-simulator/tests/test_llm.py::test_work_project_at_target_is_refused_with_a_correction_retry`
- [ ] The template says so — pinned by extending
      `agentic-simulator/tests/test_projects.py::test_llm_prompt_carries_project_guidance`
      to assert the `at_target` sentence

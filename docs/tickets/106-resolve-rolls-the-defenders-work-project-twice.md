# 106 — `resolve_tick` rolls the defender's `work_project` twice in a direct project clash

**Status:** proposed
**Priority:** P1 — silent wrongness: a contested win is recorded as a failure, the project does not advance, and a committed resource steps down
**Area:** `agentic-simulator/src/resolve.py`, `agentic-simulator/tests/test_resolve.py`, `agentic-simulator/tests/test_tick.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

When A sabotages the project B is working that week, B's proposal is
meant to be settled by the contest — "the owner's work rides the SAME
roll" (`tests/test_projects.py:1002-1003`). The resolver marks B's
contest row non-defensive so consolidation judges it, but the uncontested
loop after it only knows about attacks (`resolve.py:303-305`, `:335-345`):

    is_defensive = (
        actor == defender and not mutual and not direct_project_clash
    )
    ...
    def _is_attack(p):
        return target in faction_map and target != p["actor"]

    for p in proposals:
        if _is_attack(p):
            continue
        ...outcomes_list.append(resolve_action(p, ..., penalty=penalty))

B's `work_project` has `target: self`, so it is rolled again against
DC 12, and `consolidate_outcomes` (`resolve.py:144-160`) keeps the worse
of the two margins.

Reproduced at `def5101`, `resolve.set_rng(1)`, wardens `work_project` on
`ferry` (1/4) against mint `sabotage_project` on `ferry`: three outcomes
for two proposals — wardens `19+0 vs mint, +14, success` and wardens
`3+0 vs DC 12, -9, fail`; the consolidated wardens outcome is
`success=False, margin=-9`; `tick.apply_outcomes` writes "Negotiate the
ferry shares. — failed, margin -9" and `projects.apply_week` leaves
progress at 1; the chronicle table and the narrator ledger each carry
both rows.

With `resources_committed: {muscle: low}` the same seed reads contested
`+15` and phantom `-8`, so `apply_mechanical` (`tick.py:178-181`) steps
muscle DOWN: over seeds 1–4,000, 697 of the 2,310 weeks in which the
owner wins the contest lose a resource grade. At +0 a d20 misses DC 12
55% of the time, so most contested wins end as failures.

Origin: `a07101d` (ticket 83) introduced `direct_project_clash` and is
the only commit touching it. `test_rule_v3_ordinary_attack_does_not_overwrite_work_project`
pins the ordinary-attack case and the ferry scenario seeds only the
saboteur-wins case, so no test sees the second roll.

## Proposal

1. In `resolve_tick` (`resolve.py`), a proposal settled inside a contest
   is never rolled again below. After the contest loop:

        settled = {o["actor"] for o in outcomes_list if not o["defensive"]}

   and the uncontested loop skips `if _is_attack(p) or p["actor"] in
   settled:`. Attack rows are always non-defensive, so attacks are
   skipped exactly as today; only the direct-clash worker changes.
2. Rewrite the comment above `_is_attack` (`resolve.py:327-334`) with the
   membership rule: an attack, or a `work_project` defended in a direct
   project clash, is settled in its contest; every other proposal
   resolves uncontested.
3. `RULE_VERSION` stays 3 — the documented rule is unchanged; the code
   now matches it. Deliberate consequence: a replay recorded by the old
   code for a week with a direct clash verifies as "diverged: 3 recorded
   outcomes vs 2 recomputed", which is true of it.
4. Out of scope: weeks already written (ledger and progress are canon; a
   DM edits by hand); `consolidate_outcomes`; the ordinary-attack path.

## Acceptance criteria

- [ ] A direct project clash yields one judged outcome per actor — two
      proposals, two contest rows, no uncontested row, the worker's row
      non-defensive — pinned by
      `agentic-simulator/tests/test_resolve.py::test_direct_project_clash_settles_the_work_in_the_contest_once`
- [ ] A worker who wins the contest keeps the win end to end —
      consolidated success, event "succeeded … (contested vs …)",
      `week_deltas` `+1`, committed muscle steps up (seed 1: `+15`) —
      pinned by `agentic-simulator/tests/test_resolve.py::test_direct_project_clash_win_is_never_re_rolled_into_a_failure`
- [ ] A replay carrying the phantom row is reported diverged, never
      identical — pinned by
      `agentic-simulator/tests/test_tick.py::test_replay_verify_names_a_divergence_for_a_pre_fix_direct_clash_week`
- [ ] The ordinary-attack path and the ferry scenario are unchanged —
      `agentic-simulator/tests/test_resolve.py::test_rule_v3_ordinary_attack_does_not_overwrite_work_project`
      and `agentic-simulator/tests/test_projects.py::test_ferry_scenario_four_weeks_through_run_live`
      pass unedited

# 118 — map generation routes skip the parked-conflict gate

**Status:** proposed
**Priority:** P1/P2 — a silently bypassed gate (P1 by the severity table); the blast radius is one unwitnessed canon write
**Area:** `studio/routers/common.py`, `studio/routers/maps.py`, `studio/tests/test_maps.py`, `studio/tests/test_submission_gates.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

A campaign with an unresolved recovery conflict, or an open transaction,
refuses every publication-path writer until the DM resolves it:
`ensure_publishable` → `PublicationConflictError` → 409
(`studio/publication.py:387-408`, `routers/common.py:97-101`). The
simulation, review, knowledge, quest, place and session writers call it.

The map routes do not. `studio/routers/maps.py` imports neither
`ensure_publishable_409` nor `publication` (:51-63); its four mutating
routes — `post_city` (:689), `post_world` (:901), `post_world_map` (:934)
and `post_site` (:1116) — go straight to `submit_campaign_job`, which
performs no such check (`studio/routers/common.py:150-212`). These jobs
write canon DIRECTLY (`copy_file`, `write_text_atomic`; never
`publication.publish`, which would self-check at `publication.py:433`) and
then commit it (`canon.snapshot`, `maps.py:893, :928`). A force world-gen
therefore lands and is committed on top of a half-recovered campaign, and
the summary banner is the only trace.

Verified against `def5101` by grep: no `ensure_publishable` call in
`maps.py` and none in `submit_campaign_job`. The same grep shows the two
lore staging jobs are not gated either (`post_missing_pages` :252 and
`post_entries` :368 in `studio/routers/lore.py`); they write pending files
the same way.

## Proposal

Put the gate where every queued writer passes, not in four routes.

1. `submit_campaign_job`: for `take_lock=True`, call
   `ensure_publishable_409(name)` before `jobs.submit_queued`. A parked
   campaign answers 409 with the existing message and nothing is queued.
   `take_lock=False` jobs take no lock and write nothing; they are not
   gated.
2. Re-check inside the job, under the lock, before its first write. In
   `before_run`, after `jobs.take_turn` returns with the lock held, call
   `publication.ensure_publishable(name)` and turn
   `PublicationConflictError` into a `RuntimeError` ("refused: …"). The
   lock MUST be released before that raise: the drainer only releases
   through the callable `before_run` returns (`studio/jobs.py:255-281`),
   so an exception after `take_turn` succeeds would wedge the campaign
   lock. Same shape as the create re-check `post_world` already runs under
   the lock (`maps.py:746-753`, ticket 24 R1).
3. No per-route edits. The lore routes' jobs are covered by the same two
   places.

Out of scope: `publication_resolve` (it must stay open by definition) and
`snapshot_retry` (already gated, `routers/campaigns.py:79`); making the
map jobs publish through `publication.publish` (ticket 103 says why the
dump is not transactional).

## Acceptance criteria

- [ ] Each of the four map routes answers 409 over a parked campaign and
      queues nothing — pinned by
      `studio/tests/test_maps.py::test_map_generation_routes_409_while_a_recovery_conflict_is_parked`
- [ ] A map job already queued when the conflict is parked errors under
      the lock before its first write, and the campaign lock is free
      afterwards — pinned by
      `studio/tests/test_submission_gates.py::test_a_queued_writer_rechecks_the_gate_under_the_lock`
- [ ] The gate lives in `submit_campaign_job`: a lore staging job over a
      parked campaign is refused the same way — pinned by
      `studio/tests/test_submission_gates.py::test_every_lock_taking_job_refuses_over_a_parked_campaign`
- [ ] Unrelated campaigns and no-lock jobs are unaffected — pinned by the
      unchanged passes of
      `studio/tests/test_publication.py::test_different_campaigns_do_not_block_each_other`
      and `studio/tests/test_simdesign.py::test_design_job_takes_no_campaign_lock`
      (the existing map suites park nothing and pass as before)

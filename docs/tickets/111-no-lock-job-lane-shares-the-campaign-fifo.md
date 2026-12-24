# 111 — the no-lock job lane shares the campaign FIFO with canon writers

**Status:** proposed
**Priority:** P2 — a read-only design pass waits behind, and holds up, a half-hour week
**Area:** `studio/jobs.py`, `studio/routers/common.py`, `studio/tests/test_job_queue.py`, `studio/tests/test_simdesign.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`submit_campaign_job(..., take_lock=False)` is documented as a lane that
"must never block, nor be blocked by, a canon writer"
(`studio/routers/common.py:166-172`; `studio/routers/simulation.py:378-386`)
— but it is the same FIFO. The flag only drops the lock hook:

    job_id, position = jobs.submit_queued(name, kind, wrapped,
        before_run=before_run if take_lock else None)      # common.py:206-207

and `submit_queued` lands in the ONE per-campaign queue
(`_QUEUES.setdefault(campaign, _CampaignQueue(campaign))`,
`studio/jobs.py:352-355`) drained by one thread (:247-312).

Reproduced against `def5101` with sleep jobs through the real
`submit_campaign_job`: a `take_lock=False` job submitted during a 1.2 s
lock-lane job started +1.22 s after it — when the first ended (it saw the
campaign lock free, as designed) — and a lock-lane job submitted during a
1.2 s no-lock job likewise started only when the no-lock job ended. So a
sandbox design queues behind a running week, and a week queued behind a
design waits for the design. Lane 97 did not touch this: `jobs.py` is
unchanged since ticket 78 (`d7b68ea`).

Secondary, P3: cancelling the HEAD of the queue only flags it
(`_CampaignQueue.cancel`, `jobs.py:236-245` — `if i > 0: del
self.pending[i]`; the head is left for the drainer, which may be waiting
for the lock on it), and `queue_snapshot` lists every pending entry
(:445-451). The cancelled job is therefore reported in `queued` with
`status: "cancelled"` until the drainer next loops: up to ~5 s when the
drainer is inside `take_turn`'s acquire heartbeat (:331), and the WHOLE
remaining run of the job ahead when the drainer is executing one.
Reproduced with a 7 s job ahead: still listed at +6.1 s, gone only when
that job ended. The UI filters on status (`static/js/core.js:372-373`,
`sim.js:322-323`), so it is invisible there.

## Proposal

1. Two lanes per campaign, selected by the only thing that distinguishes
   them today — whether the job brings a lock hook: `_queue(campaign,
   lane)` keyed on `before_run is None` (no signature change; tests that
   pass `before_run=None` for "the no-lock lane" keep meaning it). Each
   lane is its own `_CampaignQueue` with its own drainer, so a second
   design still waits its turn behind the first (visible, cancellable),
   as the docstring promises.
2. `queue_snapshot(campaign)` merges the lanes without changing shape:
   `running` is the lock lane's running job, else the no-lock lane's;
   `queued` is both lanes' pending entries, each with its own lane's
   position. `cancel`, `position_of`, `last_finished` stay per job.
3. Safe by the lane's own contract: the job writes nothing
   (`test_design_writes_nothing`), and its grounding read of
   `world/geography.yaml` already retries around a concurrent Maps write
   (`studio/simdesign.py:394-415`).
4. P3: a cancelled head leaves `queued` at once. `_CampaignQueue` records
   the entry it is taking the turn for (`turn_taking`, set under `mu`
   where it peeks `pending[0]`, cleared when `before_run` returns);
   `cancel` removes the head from `pending` unless it IS that entry (then
   flag only, as today).

Out of scope: priority between the lanes; anything in `static/js`.

## Acceptance criteria

- [ ] A no-lock job submitted while a lock-lane job runs in the same
      campaign starts without waiting for it — pinned by
      `studio/tests/test_job_queue.py::test_no_lock_job_does_not_wait_for_a_lock_lane_job`
- [ ] A lock-lane job submitted while a no-lock job runs starts without
      waiting for it — pinned by
      `studio/tests/test_job_queue.py::test_no_lock_job_does_not_block_a_lock_lane_job`
- [ ] The snapshot still reports a running and a queued no-lock job, and a
      second no-lock job still queues at position 1 and is cancellable —
      pinned by
      `studio/tests/test_job_queue.py::test_queue_snapshot_merges_both_lanes`
      and the unchanged
      `studio/tests/test_job_queue.py::test_last_finished_orders_by_finish_not_submit`
- [ ] The lane still takes no lock and writes nothing — pinned by the
      unchanged passes of
      `studio/tests/test_simdesign.py::test_design_job_takes_no_campaign_lock`
      and `studio/tests/test_simdesign.py::test_design_writes_nothing`
- [ ] (P3) A cancelled head is absent from `queue_snapshot()["queued"]`
      immediately, while a job runs ahead — pinned by
      `studio/tests/test_job_queue.py::test_cancelled_head_leaves_the_queue_snapshot_at_once`

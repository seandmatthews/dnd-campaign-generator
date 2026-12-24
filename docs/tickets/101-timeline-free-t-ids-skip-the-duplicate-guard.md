# 101 — timeline: a free `t`-id skips the in-batch duplicate guard

**Status:** proposed
**Priority:** P1 — duplicate entries land in `lore/timeline.yaml` silently
**Area:** `studio/timeline.py`, `studio/tests/test_review.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`timeline.append` (`studio/timeline.py:82-97`) refuses two entries of one
batch that carry the same title and text — but only on the path that
allocates an id. An entry whose own id matches `^t\d+$` and is free
`continue`s before the identity is checked or recorded:

    if eid and T_ID_RE.match(eid) and int(eid[1:]) not in existing:
        existing.add(int(eid[1:]))  # also guards duplicate ids within the batch
        continue  # keep the entry's own t-id                                (:86)
    identity = (str(entry.get("title") or ""), str(entry.get("text") or ""))
    if identity != ("", "") and identity in seen:
        raise TimelineConflict(...)                                         (:87-93)
    ...
    seen.add(identity)                                                      (:97)

Every loregen entry takes that `continue`: loregen stages
`"id": f"t{next_id + i:04d}"` with `next_id` one past the timeline's top id
(`studio/loregen.py:561-565`), so the ids are free by construction. Two
identical entries in one generated batch therefore both append, and the
review route's 409 never fires.

Reproduced against `def5101` by calling `timeline.append` directly: canon
`t0001`-`t0003`, batch `[t0004, t0005]` with the same title and text →
no `TimelineConflict`, result `[…, t0004, t0005]`. The same pair with ids
that collide with canon, or with no ids at all, raises. The guard works
for every shape except the one loregen produces.

Two adjacent shapes:

- Same id twice (`t0004`, `t0004`) with the same content slips too: the
  first `continue`s, the second is renumbered, `seen` is still empty.
  `_select` refuses duplicate ids only when ids are named; `all: true`
  returns every index (`studio/routers/review.py:137-138`).
- Week-staged entries are NOT affected: `build_week_entries` mints
  `pw{week}-{n}` ids (`studio/timeline.py:158`), which never match `^t\d+$`
  and always reach the identity check.

## Proposal

Run the identity guard for every chosen entry, before the id decision. In
`timeline.append`, move the `identity` computation, the `seen` check and
`seen.add(identity)` above the `continue`, so each iteration reads: check
identity → record identity → keep a free own id, otherwise allocate one.

Id allocation is untouched (ticket 37), and `seen` stays per-batch: a
repeat of content already in canon is still not refused (ticket 40 — do
not reintroduce a canon-wide check). The `all: true` same-id case closes
by itself.

Out of scope: making loregen refuse duplicates at generation time (the
approve guard is the backstop); same id with DIFFERENT content under
`all: true`, which stays allowed and is renumbered as ticket 37 ruled.

## Acceptance criteria

- [ ] Two entries with the same title and text and free sequential `t`-ids
      (the loregen shape) are refused with 409 naming the title, and the
      timeline and the pending file are byte-identical afterwards —
      pinned by `studio/tests/test_review.py::test_approve_refuses_in_batch_duplicate_with_free_t_ids`
- [ ] Two entries sharing one id and one content are refused under
      `all: true` — pinned by
      `studio/tests/test_review.py::test_approve_all_refuses_same_id_same_content`
- [ ] `timeline.append` checks the identity before keeping an id: a direct
      call with the loregen shape raises `TimelineConflict` — pinned by
      `studio/tests/test_review.py::test_timeline_append_checks_identity_before_the_t_id`
- [ ] Existing contracts hold — pinned by the unchanged passes of
      `studio/tests/test_review.py::test_approve_refuses_in_batch_duplicate`
      (ids absent or colliding),
      `studio/tests/test_review.py::test_approve_lands_exact_canon_repeat`
      (ticket 40) and
      `studio/tests/test_review.py::test_approve_keeps_t_ids_and_renumbers_collisions`
      (ticket 37)

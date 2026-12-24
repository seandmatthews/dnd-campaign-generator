# 121 — the places CLI publishes without a snapshot

**Status:** proposed
**Priority:** P2 — canon changes that never reach the undo trail until a reboot
**Area:** `studio/places.py`, `studio/publication.py`, `studio/routers/common.py`, `studio/tests/test_places.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`places.link` and `places.associate` publish through `publication.publish`
(`studio/places.py:1087-1095`) and return. The HTTP routes finish the
publication — snapshot the campaign and settle the transaction
(`studio/routers/places.py:126-129, 161-165, 196-200`, through
`finalize_publication`). The CLI does not:

    elif args.cmd == "link":
        out = link(args.campaign, args.place_id, page=args.page)     # :1711
    elif args.cmd == "associate":
        out = associate(...)                                          # :1715-1719

`places.py` contains no snapshot call at all (the only "snapshot" in the
file is `_page_snapshot`). Reproduced against `def5101`:
`places._cli(["link", …])` → exit 0, one transaction with
`status: "complete"`, `snapshot: None`, `needs_snapshot` True, and
`canon.snapshot_result` never called.

Consequences: the page edit is on disk but not in the undo trail until the
next boot's `_retry_snapshot` or a manual snapshot retry; until then the
summary reports a transaction that needs a snapshot
(`studio/routers/campaigns.py:53-56`) and the UI shows the snapshot banner.
The CLI also skips the routes' `ensure_publishable_409`, so it writes over
a parked recovery conflict.

## Proposal

1. Move the three lines of `finalize_publication`
   (`studio/routers/common.py:62-69`) into
   `publication.finalize(name, tx_id, message) -> dict`
   (`canon.snapshot_result` + `after_snapshot`); `routers.common.finalize_publication`
   delegates to it. The CLI must not import `routers.common` (it pulls in
   fastapi and the job queue).
2. `_cli`: for the mutating subcommands, call
   `publication.ensure_publishable(name)` first — a
   `PublicationConflictError` prints its message and returns 1, nothing
   written; after a publish that produced a transaction, call
   `publication.finalize(name, out["transaction"], <the route's message>)`
   and print the snapshot state beside the existing line.
3. `patch` has no CLI subcommand today; the helper is shared so adding one
   needs no third copy.

Out of scope: new subcommands; the HTTP routes (unchanged).

## Acceptance criteria

- [ ] `places.py link` snapshots canon once with the route's message and
      leaves a settled transaction (snapshot recorded, payload pruned on an
      OK state) — pinned by
      `studio/tests/test_places.py::test_cli_link_snapshots_canon_and_settles_the_transaction`
- [ ] `places.py associate` does the same — pinned by
      `studio/tests/test_places.py::test_cli_associate_snapshots_canon`
- [ ] Over a parked recovery conflict the CLI refuses, writes nothing and
      exits non-zero — pinned by
      `studio/tests/test_places.py::test_cli_link_refuses_over_a_parked_conflict`
- [ ] The HTTP routes behave as before — pinned by the unchanged passes of
      `studio/tests/test_places.py::test_link_sim_only_place_adopts_sim_id`,
      `studio/tests/test_places.py::test_association_routes_entity_event_revision_checks`
      and `studio/tests/test_lock_flag_hygiene.py::test_snapshots_run_inside_campaign_lock`

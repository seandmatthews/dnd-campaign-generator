# 119 — `resolve("apply")` prunes a transaction that has no receipt yet

**Status:** proposed
**Priority:** P2 (prune half: a retried approval can apply twice) / P3 (snapshot missing from idempotent retries)
**Area:** `studio/publication.py`, `studio/routers/review.py`, `studio/tests/test_publication.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

A publication records its idempotency key in the manifest
(`studio/publication.py:495`) and its receipt only after `publish` returns.
If the process dies between the two, a repeat of the request is answered
from the transaction: `_prior_result` finds no receipt, then
`transaction_for_key` reads the manifest (`studio/routers/review.py:516-544`).
Boot recovery knows to keep it:

    if snap["state"] in SNAPSHOT_OK_STATES:
        key = manifest.get("idempotency_key")
        if key and receipt(name, key) is None:
            # Crash happened before the caller wrote its receipt: keep
            # manifest.json so transaction_for_key() still finds this ...
            for sub in ("before", "after"):
                shutil.rmtree(tx_dir / sub, ignore_errors=True)      # :707-716

`resolve(…, "apply")` lacks that guard. It marks the transaction complete,
takes the snapshot and prunes the whole directory on success (:778-779):

    if m["snapshot"].get("state") in SNAPSHOT_OK_STATES:
        _prune(tx_dir)

So the sequence crash → external edit parks the transaction as a conflict
→ the DM applies it → the snapshot is fine → the manifest is gone. The
client's retry of the original request now finds neither receipt nor
transaction, falls through `_prior_result`, and — the campaign being
publishable again — applies the approval a second time. While the conflict
was parked, that same retry was stopped by `ensure_publishable_409`
(`review.py:588`). Verified against `def5101` by reading — the two blocks sit
side by side (`publication.py:695-718` and `:721-786`) and the asymmetry
is unambiguous.

Second half (P3): `approve_items` and `post_delete` record the receipt
BEFORE the snapshot exists (`review.py:769` then :781; :830 then :831), and
retries return that receipt as is (:531, :597, :801). Reproduced: a first
approve answers with `snapshot`; the stored receipt and the idempotent
retry both lack the key. The proposal flow already backfills
(`receipt_with_snapshot`, `publication.py:851-870`) and is, by its own
docstring, not shared with review (:858-862).

## Proposal

1. Factor the settle block of `_retry_snapshot` (:707-718) into
   `_settle_snapshot(name, tx_dir, manifest)` and call it from both
   `_retry_snapshot` and `resolve("apply")`: record the snapshot; on an OK
   state drop the `before/` and `after/` payloads; drop `manifest.json`
   too only when the manifest has no idempotency key or its receipt
   already exists — otherwise keep it and log that it awaits its receipt.
   `resolve`'s response already carries `snapshot` (:785-786).
2. `record_receipt`: after writing a receipt, prune every COMPLETE
   transaction carrying the same key whose snapshot is in
   `SNAPSHOT_OK_STATES` — it was waiting for exactly this receipt. (Today
   nothing prunes a manifest-only leftover once its receipt lands:
   `needs_snapshot` is False and `cap_retained_transactions` skips it.)
3. `approve_items` / `post_delete`: after `finalize_publication`, record
   the receipt again (the result now carries `snapshot`), and read through
   `publication.receipt_with_snapshot` at the three retry sites so a
   receipt written before that re-record is backfilled from the manifest.

Out of scope: `after_snapshot` (every caller records its receipt first);
the proposal accept flow.

## Acceptance criteria

- [ ] After `resolve("apply")` on a keyed transaction whose receipt was
      never written, `manifest.json` remains (payloads gone) and
      `_prior_result` answers a retry from it instead of re-applying —
      pinned by
      `studio/tests/test_publication.py::test_resolve_apply_keeps_the_manifest_while_the_receipt_is_missing`
- [ ] Once that receipt is recorded, the leftover transaction directory is
      pruned — pinned by
      `studio/tests/test_publication.py::test_a_settled_transaction_is_pruned_once_its_receipt_lands`
- [ ] An idempotent approve retry and an idempotent delete retry answer
      with the same `snapshot` as the first call — pinned by
      `studio/tests/test_publication.py::test_review_idempotent_retries_carry_the_snapshot`
- [ ] Unkeyed transactions still prune on apply and the existing retry
      contracts hold — pinned by the unchanged passes of
      `studio/tests/test_publication.py::test_resolve_apply_reproduces_crlf_and_finalizes_the_snapshot`,
      `studio/tests/test_publication.py::test_duplicate_approve_applies_once`,
      `studio/tests/test_publication.py::test_approve_after_restart_still_idempotent`
      and `studio/tests/test_publication.py::test_snapshot_unavailable_is_visible_and_retry_prunes`

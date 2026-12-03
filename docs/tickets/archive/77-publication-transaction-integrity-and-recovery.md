# 77 — Fix `publication.py` and `proposal_flows.py` canon integrity & crash-recovery bugs

**Status:** completed (2026-12-02)
**Priority:** P1 — missing `text` silently overwrites canon with literal `"None"`; boot-recovered transactions are never snapshotted or pruned; recovery/apply mutate target 1 before checking target 2
**Area:** `studio/publication.py`, `studio/proposal_flows.py`, `studio/routers/campaigns.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Missing `text` coerced to literal `"None"` (`studio/publication.py:418-421`):**
   - `text = None if delete else str(w.get("text"))` evaluates `str(None)` → `"None"` when `"text"` is omitted or `None`, making `if not delete and text is None:` unreachable dead code and silently overwriting canon files with `"None"`.
2. **Boot-recovered transactions are never snapshotted, surfaced, retried, or pruned (`studio/publication.py:468, 508, 634-661, 750-752`, `studio/routers/campaigns.py:54-57, 84-87`):**
   - Manifests start with `"snapshot": None`. When `recover_campaign()` rolls an open transaction forward to `"complete"` (or a server crashes between `publish()` and `after_snapshot()`), `_retry_snapshot()` immediately returns on `if not manifest.get("snapshot")`.
   - `campaign_summary()` and `POST /api/campaign/{name}/snapshot` only inspect `(t.get("snapshot") or {}).get("state") in NO_SNAPSHOT_STATES`, and `cap_retained_transactions()` skips `snap is None`. Result: live canon stays uncommitted in git, the UI shows no warning, and `.studio-transactions/<tx>/` leaks on disk permanently.
3. **Duplicate / case-colliding targets park unresolvable conflicts (`studio/publication.py:414-502`):**
   - `publish()` does not reject duplicate target paths (or Windows case-colliding paths like `Foo.md` and `foo.md`). Staging overwrites `after/` with `v2`, apply writes `v1` then `v2`, verification fails on entry 1, and boot recovery parks a `conflict` that even `resolve("apply")` can never apply.
4. **Recovery and `resolve("apply")` mutate live disk before validating remaining targets (`studio/publication.py:598-623, 688-707`):**
   - Both functions overwrite target 1 on disk before checking whether target 2 has an external edit or a corrupted staged after-image, violating *"live bytes untouched"*.
5. **Additional `publication.py` defects (`lines 198-254, 513-524, 835-855`):**
   - `_safe_target()` checks `TX_DIR_NAME` case-sensitively (Windows allows `.STUDIO-TRANSACTIONS/...` before creation), allows `"."` (campaign root directory → 500 `IsADirectoryError`), and does not block `.git`.
   - `_write_json()` leaks `.tmp` files if write/replace fails; `_read_live()` decodes non-UTF-8 as `latin-1` and re-encodes as UTF-8 (corrupting before-images); `_tx_root()` only writes `.gitignore` if `not root.is_dir()`; `transaction_snapshot()`/`after_snapshot()` bypass `_tx_path()`.
6. **`proposal_flows.py` canonicalization & recovery bugs (`studio/proposal_flows.py:68-69, 90-117, 139-144, 219-225`):**
   - Idempotency key hashes raw `name` instead of `spine.canonical_name(name)`, breaking idempotent replay on case/dot aliases.
   - `links.linkify_chronicle()` mutates live chronicles *after* `publication.publish()` closes the transaction (diverging live bytes from the transaction's `after` image).
   - The `prior_tx` crash-recovery branch skips `linkify_chronicle()`, leaves `proposals.set_status()` unguarded against `ProposalError`, drops `sessions.on_accepted()`'s return status (`draft_update`), and passes `None` for `chron` to `accept_message()`.
   - `accept_locked()` writes `sessions/None/decisions/...` if `session_id` is empty, crashes 500 if `extra["decision"]` is not a dict, and maps damaged-bundle `ProposalError` to 404 instead of 422.

## Proposal

1. `studio/publication.py`:
   - Check `raw_text = w.get("text"); if not delete and raw_text is None: raise PublicationError(...)` before `str(raw_text)`.
   - Treat `manifest.get("snapshot") is None` as needing a snapshot in `_retry_snapshot()`, `cap_retained_transactions()`, `routers/campaigns.py:campaign_summary()`, and `POST /snapshot`.
   - Reject duplicate and case-folded duplicate target paths in `publish()`.
   - Make `recover_campaign()` and `resolve("apply")` two-phase: validate every target's current revision and staged after-image hash *first*, and write live files only if all targets pass.
   - Harden `_safe_target()` (case-insensitive `TX_DIR_NAME` and `.git` block, reject `"."` / empty relative path), clean up `tmp` in `_write_json()`, store/read before/after images as raw `bytes` (no `latin-1` transcoding), ensure `_tx_root() / ".gitignore"` exists even when the dir exists, and validate `tx_id` via `_tx_path()` in `transaction_snapshot()`/`after_snapshot()`.
2. `studio/proposal_flows.py`:
   - Canonicalize `name = spine.canonical_name(name)` before computing the idempotency key.
   - Linkify chronicle texts in memory *before* passing them into `publication.publish()` so the transaction owns the final bytes (and `prior_tx` recovery needs no post-hoc linkify).
   - Fix `prior_tx` recovery to guard `proposals.set_status()`, record `draft_update`, and recover chronicle title when available; validate non-empty `session_id` and dict `extra["decision"]`; map damaged-bundle `ProposalError` to 422.

## Acceptance criteria

- [x] `publish()` raises `PublicationError` when a non-delete write has `text=None` or omits `"text"`, and refuses duplicate / case-colliding target paths — pinned by `studio/tests/test_publication.py::test_publish_rejects_missing_text_and_duplicate_targets`
- [x] Boot recovery takes a git snapshot (and prunes on success, or caps on unavailable) for transactions with `snapshot=None` — pinned by `studio/tests/test_publication.py::test_recover_snapshots_and_prunes_rolled_forward_tx`
- [x] `recover_campaign()` and `resolve("apply")` leave target 1 untouched on disk when target 2 conflicts or has a corrupt staged image — pinned by `studio/tests/test_publication.py::test_recovery_and_apply_validate_all_before_writing`
- [x] `_safe_target()` blocks `.STUDIO-TRANSACTIONS`, `.git`, and `"."`; `_read_live`/staging preserve raw non-UTF-8 bytes; `_write_json()` cleans up `.tmp` on failure — pinned by `studio/tests/test_publication.py::test_safe_target_and_raw_before_image_hygiene`
- [x] `proposal_flows.accept_locked()` canonicalizes campaign name for idempotency keys, linkifies chronicles inside the transaction, handles `prior_tx` cleanly, and rejects missing `session_id`/non-dict `decision` — pinned by `studio/tests/test_review_fixes.py::test_proposal_flows_canonical_key_and_transactional_linkify`

## Implementation notes (2026-12-02)

- `studio/publication.py`:
  - Checked `raw_text = w.get("text")` before `str()` in `publish()` so omitted or `None` text raises `PublicationError` instead of writing `"None"`; rejected duplicate and case-folded duplicate target paths before staging.
  - Added `needs_snapshot()` treating `status == "complete"` with `snapshot is None` or `state in NO_SNAPSHOT_STATES` uniformly across `_retry_snapshot()`, `cap_retained_transactions()`, and `studio/routers/campaigns.py` (`campaign_summary()` and `POST /snapshot`).
  - Made `_recover_campaign_locked()` and `resolve("apply")` two-phase so every target's current revision and staged `after` image hash are verified before any live file is modified.
  - Hardened `_safe_target()` (case-insensitive `.studio-transactions`/`.git` checks, reject `"."`), ensured `_tx_root()` always creates `.gitignore`, cleaned up `.tmp` files in `_write_json()` on failure, preserved raw non-UTF-8 bytes in before-images (`_read_live_bytes`/`_write_image_bytes`), and validated `tx_id` via `_tx_path()` in `transaction_snapshot()`/`after_snapshot()`.
- `studio/proposal_flows.py`:
  - Canonicalized `name = spine.canonical_name(name)` before computing the idempotency key.
  - Linkified chronicle texts in memory via `links.linkify_text()` before `publication.publish()` so the transaction owns the final bytes.
  - Hardened `prior_tx` recovery (`draft_update`, guarded `proposals.set_status()`, recovered `chron` title), validated non-empty `session_id` and dict `decision`, and mapped damaged-bundle `ProposalError` to HTTP 422.
- Verified with `pytest studio/tests/test_publication.py studio/tests/test_review_fixes.py studio/tests/test_campaigns.py studio/tests/test_snapshot_policy.py`.

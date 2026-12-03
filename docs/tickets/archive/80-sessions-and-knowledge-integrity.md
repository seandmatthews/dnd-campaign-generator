# 80 — Harden session staging, draft validation, and knowledge/disclosure consistency

**Status:** completed (2026-12-02)
**Priority:** P2 — TOCTOU in `sessions.prepare`; manual drafts accept forged fields and skip confirmation revalidation; knowledge upsert/supersede/reconcile have state-desync and post-commit 500 bugs
**Area:** `studio/sessions.py`, `studio/routers/sessions.py`, `studio/knowledge.py`, `studio/routers/knowledge.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **`sessions.prepare()` TOCTOU & missing conflict gate (`studio/sessions.py:796-830, 914-958, 1005-1028`):**
   - Lock 1 records `base_revisions` for `state.yaml`, `knowledge.yaml`, and `party-knowledge.yaml`, then releases the lock during engine execution. Later, `prepare()` reads `knowledge.yaml` (line 914) and `party-knowledge.yaml` (line 958) unlocked, and Lock 2 re-checks only `state.yaml` and the draft — never re-checking `knowledge.yaml` or `party-knowledge.yaml`, and never calling `publication.ensure_publishable(name)`. A concurrent fact write/reveal produces an inconsistent proposal pinned to stale base revisions.
2. **Draft forging, unbounded manual suggestions, skipped revalidation, and sort order (`studio/sessions.py:264, 366-371, 466-484, 796-810`, `studio/routers/sessions.py:100-170`):**
   - `save_draft()` and `add_suggestions()` do not strip server-owned fields (`status`, `proposal`, `accepted`), do not validate client-supplied `id` against `_ID_RE`, allow duplicate IDs in `save_draft()`, and do not enforce `SUGGESTIONS_MAX` (memory/CPU DoS).
   - `prepare()` checks persisted `s.get("validation")` without re-running `validate_draft()`, allowing stale or hand-edited `validation: []` to bypass confirmation gates (`resource_grade`, `knowledge_visibility`) and roster/place/evidence checks.
   - `list_sessions()` sorts by random UUID directory names (`session-<uuid4>`) instead of `created` timestamps.
   - `routers/sessions.py` returns `422` instead of `404` for unknown session/draft on write endpoints, while `post_extract` maps invalid IDs (`422`) to `404`.
3. **Knowledge store update, supersession, disclosure desync, and post-commit 500 (`studio/knowledge.py:126-175, 246-261, 298-322`, `studio/routers/knowledge.py:135, 168, 173-194, 224-271`, `studio/sessions.py:926-940`):**
   - Upserting with a non-existent `id` silently creates a new UUID fact instead of 404; upserting a `superseded` fact mutates it while leaving `status: "superseded"`.
   - Superseding an already-`superseded` fact silently overwrites `superseded_by`; `supersede_fact_tx` drops `source_file` when omitted; and `sessions.prepare` (lines 926-940) drops both `week` and `source_file` on supersede.
   - Downgrading a revealed fact to `dm_only` or superseding/editing it leaves stale text in `simulation/party-knowledge.yaml` handouts.
   - `post_reconcile` (`routers/knowledge.py:192`) uses `f["id"]` after using `f.get("id")` on line 181, crashing 500 post-commit if an earlier fact lacks `id`.
   - `post_knowledge` and `post_supersede` call `knowledge.compile_state_section(name)` *after* releasing the campaign lock; `post_reconcile`/`post_reveal`/`post_revoke` skip `ensure_publishable_409(name)`; missing `fact_id` on `post_supersede`/`post_reveal` returns 422 instead of 404.

## Proposal

1. `studio/sessions.py` & `routers/sessions.py`:
   - In `prepare()`, call `publication.ensure_publishable(name)` under Lock 1 and Lock 2, re-check `knowledge.yaml` and `party-knowledge.yaml` revisions under Lock 2 (aborting with `SessionConflict` on mismatch), and build knowledge/disclosure after-images inside Lock 2 (or from locked snapshots).
   - Strip server-owned fields (`status`, `proposal`, `accepted`), validate/deduplicate `id`s against `_ID_RE`, and cap manual suggestions in `save_draft()` and `add_suggestions()`.
   - Re-run `validate_draft(name, draft)` inside `prepare()` before `_check_blockers(selected)`.
   - Sort `list_sessions()` by `created` descending (with `session_id` tiebreaker).
   - Distinguish `SessionNotFound` (404) from `SessionError` (422) cleanly across `routers/sessions.py`.
2. `studio/knowledge.py` & `routers/knowledge.py`:
   - Raise not-found (404) when `POST /knowledge` supplies an unknown `id`, and raise 409/422 when editing or re-superseding an already-`superseded` fact.
   - Preserve `week` and `source_file` on supersede in both `supersede_fact_tx` and `sessions.prepare`.
   - When superseding or downgrading a fact's visibility to `dm_only`, surface or mark any active party disclosure (e.g., flag stale disclosure in response or revoke/mark superseded in `party-knowledge.yaml` — document choice cleanly in Implementation notes).
   - Change `f["id"]` to `f.get("id")` in `post_reconcile`; move `compile_state_section()` inside the campaign lock; call `ensure_publishable_409(name)` on mutating knowledge/disclosure routes; return 404 for unknown `fact_id`.

## Acceptance criteria

- [x] `sessions.prepare()` raises 409 (`SessionConflict`) if `knowledge.yaml` or `party-knowledge.yaml` changed between Lock 1 and Lock 2, and re-runs `validate_draft()` before staging — pinned by `studio/tests/test_sessions.py::test_prepare_rechecks_knowledge_revisions_and_revalidates`
- [x] `save_draft()`/`add_suggestions()` strip `status`/`proposal`/`accepted`, validate/deduplicate IDs, and enforce `SUGGESTIONS_MAX`; `list_sessions()` orders newest `created` first — pinned by `studio/tests/test_sessions.py::test_draft_sanitization_cap_and_session_order`
- [x] `knowledge` upsert refuses unknown IDs (404) and superseded facts (409/422), refuses double-supersession, preserves `week`/`source_file`, and `post_reconcile` tolerates facts missing `"id"` — pinned by `studio/tests/test_knowledge.py::test_knowledge_upsert_supersede_and_reconcile_guards`
- [x] `post_knowledge`/`post_supersede` run `compile_state_section()` under the campaign lock and mutating disclosure/reconcile routes call `ensure_publishable_409()` — pinned by `studio/tests/test_knowledge.py::test_knowledge_lock_and_publishable_gates`

## Implementation notes (2026-12-02)

- **`studio/sessions.py`, `studio/routers/sessions.py`, `studio/server.py`:**
  - Added `SessionNotFound(SessionError)` mapped to HTTP `404` globally in `server.py`; tightened `_check_id()` to verify the `{what}-` prefix so invalid IDs return `422` across all routes (including `GET /sessions/{id}` and `POST /extract`) while unknown valid IDs return `404`.
  - Added `_sanitize_new_suggestion()` used by `save_draft()` and `add_suggestions()` to strip server-owned fields (`status`, `proposal`, `accepted`), validate client-supplied IDs against `_ID_RE` (`suggestion-` prefix), reject duplicates, and enforce `SUGGESTIONS_MAX` (also enforced on `update_draft()` along with duplicate-ID rejection).
  - Updated `list_sessions()` to sort by `(created, session_id)` descending.
  - Hardened `prepare()`: calls `publication.ensure_publishable(name)` under Lock 1 and Lock 2 (mapping `PublicationConflictError` to `SessionConflict`), re-runs `validate_draft(name, draft)` under Lock 1 before blocker/conflict/dependency checks, re-checks `simulation/state.yaml`, `simulation/knowledge.yaml`, and `simulation/party-knowledge.yaml` revisions under Lock 2, constructs knowledge/disclosure after-images and compiles `after_doc["knowledge"]` inside Lock 2, preserves `week` and `source_file` on `supersedes_fact_id`, and revokes any active party disclosure of superseded facts atomically on acceptance.
- **`studio/knowledge.py`, `studio/briefing.py`, `studio/routers/knowledge.py`:**
  - Added `KnowledgeNotFound(KnowledgeError)` (404) and `KnowledgeConflict(KnowledgeError)` (409).
  - `_apply_upsert()` refuses unknown `fact_id` (404) and already-superseded facts (409); `apply_fact_records()`, `supersede()`, and `supersede_fact_tx()` refuse unknown IDs (404) and double-supersession (409) and carry forward `week` and `source_file` via `_carry_source_file()`.
  - Disclosure consistency policy: transactional knowledge writes (`record_fact_tx`, `supersede_fact_tx`) capture `simulation/party-knowledge.yaml` in `base_revisions` and atomically sync active disclosures in the same `publication.publish()` transaction — superseding or downgrading a revealed fact away from `public` revokes it from `party-knowledge.yaml` (`disclosure_sync: "revoked"`), while editing a revealed `public` fact updates its revealed text (`disclosure_sync: "updated"`).
  - Moved `compile_state_section()` inside `campaign_lock_nowait` in `post_knowledge` and `post_supersede`; added `ensure_publishable_409(name)` inside the lock on `post_reconcile`, `post_reveal`, and `post_revoke`; replaced `f["id"]` with `f.get("id")` in `post_reconcile`; raised `KnowledgeNotFound` from `briefing.reveal()` when `fact_id` does not exist so `post_reveal` returns 404.
- **Test hygiene:** Fixed `studio/tests/test_simulation.py::test_create_state_long_city_name_matches_place_id` (from Ticket 79) to use `tmp_spine_root` instead of read-only `spine_root`.

# 80 — Harden session staging, draft validation, and knowledge/disclosure consistency

**Status:** proposed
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

- [ ] `sessions.prepare()` raises 409 (`SessionConflict`) if `knowledge.yaml` or `party-knowledge.yaml` changed between Lock 1 and Lock 2, and re-runs `validate_draft()` before staging — pinned by `studio/tests/test_sessions.py::test_prepare_rechecks_knowledge_revisions_and_revalidates`
- [ ] `save_draft()`/`add_suggestions()` strip `status`/`proposal`/`accepted`, validate/deduplicate IDs, and enforce `SUGGESTIONS_MAX`; `list_sessions()` orders newest `created` first — pinned by `studio/tests/test_sessions.py::test_draft_sanitization_cap_and_session_order`
- [ ] `knowledge` upsert refuses unknown IDs (404) and superseded facts (409/422), refuses double-supersession, preserves `week`/`source_file`, and `post_reconcile` tolerates facts missing `"id"` — pinned by `studio/tests/test_knowledge.py::test_knowledge_upsert_supersede_and_reconcile_guards`
- [ ] `post_knowledge`/`post_supersede` run `compile_state_section()` under the campaign lock and mutating disclosure/reconcile routes call `ensure_publishable_409()` — pinned by `studio/tests/test_knowledge.py::test_knowledge_lock_and_publishable_gates`

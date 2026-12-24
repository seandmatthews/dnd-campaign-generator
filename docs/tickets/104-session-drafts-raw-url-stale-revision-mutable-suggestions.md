# 104 — session drafts: a raw provider URL and a revision the status writes never bump

**Status:** proposed
**Priority:** P1 for A (credentials persisted into the campaign) / P2 for B (stale editor, mutable accepted suggestions)
**Area:** `studio/sessions.py`, `studio/tests/test_sessions.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

A. `run_extraction` records which provider answered
(`studio/sessions.py:1399-1402`):

    cfg = llm_client.resolve_config()
    run_record["model"] = cfg.get("model")
    run_record["base_url"] = cfg.get("url")      # :1402 — raw

`resolve_config` builds `"url": (base or API_BASE_DEFAULT) +
"/chat/completions"` from `LLM_BASE_URL` as written
(`studio/llm_client.py:165, 175-179`). A base URL carrying userinfo or a
query token is persisted verbatim in the draft's `run_record` (`save_draft`,
:426; `_save_yaml`, :438) — inside the campaign, its git history and every
export. The other recorder sanitizes: `engines.py:683` stores
`llm_client.sanitize_url(cfg.get("url") or "")`.

B. Three status transitions save the draft without bumping
`draft["revision"]`: `prepare` (:1186-1190), `on_accepted` (:1258-1264)
and `on_discarded` (:1292-1298). Only `update_draft` (:512),
`add_suggestions` (:555) and `save_draft` (:440) bump it, and
`update_draft`'s lock check IS that revision (:464). A tab opened before a
prepare or an accept therefore still passes the check, and `update_draft`
then replaces the list wholesale (:511 `draft["suggestions"] = incoming`),
protecting only status/proposal/accepted on ids the submission still
carries (:487-493). An omitted prepared or accepted suggestion is deleted;
a carried one has its other fields rewritten.

Reproduced against `def5101` with the real functions: `save_draft` at
revision 1 → `on_accepted` (status `accepted`, revision STILL 1) →
`update_draft(expected_revision=1, suggestions=[{…, "text": "REWRITTEN"}])`
passed and rewrote an accepted suggestion;
`update_draft(expected_revision=1, suggestions=[])` deleted it.

## Proposal

A. `run_record["base_url"] = llm_client.sanitize_url(cfg.get("url") or "")`
   — the `engines.py:683` form. Existing drafts are not migrated: git
   history already holds anything ever written, and a DM who configured a
   token-bearing URL should rotate the token.

B. One rule for every draft writer: a save that changes a suggestion's
   status is a revision.

1. Add `sessions._bump(draft)` (`revision = int(revision or 0) + 1`) and
   call it in `prepare`, `on_accepted` and `on_discarded` beside each
   `_save_yaml(_draft_path(...), draft)` that follows a status change;
   switch the three existing bumps to it. `prepare`'s re-check (:1016-1021)
   compares the revision captured at :908 and runs BEFORE the status
   write, so it is unaffected.
2. `update_draft` treats a suggestion whose status is `prepared` or
   `accepted` as a server-owned record: kept verbatim whether or not the
   submission carries it, and a client copy of it is ignored. Open
   suggestions keep today's merge; new cards keep today's path. A
   prepared/accepted suggestion can no longer be deleted from the editor —
   corrections go into a new draft, as `_selected_open` already says
   (:770-773).
3. No frontend change: the Sessions tab leaves for the Simulation tab after
   a successful prepare (`studio/static/js/sessions.js:622`) and treats a
   draft-revision 409 as "reload" (:636-641).

## Acceptance criteria

- [ ] A — the recorded `run_record["base_url"]` carries no userinfo and no
      query — pinned by
      `studio/tests/test_sessions.py::test_extraction_run_record_sanitizes_the_base_url`
- [ ] B1 — prepare, accept and discard each leave the draft revision one
      higher than before — pinned by
      `studio/tests/test_sessions.py::test_status_transitions_bump_the_draft_revision`
- [ ] B1 — a submission holding a pre-transition revision is refused with
      `SessionConflict` and writes nothing — pinned by
      `studio/tests/test_sessions.py::test_update_draft_refuses_a_revision_from_before_the_transition`
- [ ] B2 — prepared and accepted suggestions survive `update_draft`
      verbatim, whether the submission rewrites or omits them — pinned by
      `studio/tests/test_sessions.py::test_update_draft_keeps_prepared_and_accepted_suggestions_verbatim`
- [ ] Existing contracts hold — pinned by the unchanged passes of
      `studio/tests/test_sessions.py::test_stale_draft_editor_409`,
      `studio/tests/test_sessions.py::test_already_accepted_suggestion_cannot_reapply`
      and `studio/tests/test_sessions.py::test_manual_prepare_accept_end_to_end`

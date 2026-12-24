# 94 — Campaign-file blocklist (`sessions/`, `knowledge.yaml`) and job campaign scope

**Status:** completed (2026-12-23)
**Priority:** P2 — sensitive DM-only campaign files were reachable through `/campaign-file`, and stale job polls/cancels across the campaign switcher were not checked server-side
**Area:** `studio/server.py`, `studio/routers/system.py`, `studio/static/js/core.js`, `studio/API.md`, `studio/tests/test_hardening.py`, `studio/tests/test_job_queue.py`, `studio/tests/js/test_job_campaign_scope.cjs`
**Found by:** security & switcher-isolation review, 2026-12-20

## Problem

1. `_NoDotGit` (`/campaign-file/{name}/{path}` in `studio/server.py`) blocked internal dot-dirs and `llm.env*`, but still served `sessions/` (DM session notes & extraction drafts) and `simulation/knowledge.yaml` (which carries `dm_only`/`restricted` facts), neither of which the UI ever reads through `/campaign-file`.
2. `GET /api/jobs/{id}` and `POST /api/jobs/{id}/cancel` accepted only `job_id` with no optional `campaign` scope, so a stale client holding a job id from a previous campaign could poll or cancel it without the server flagging the cross-campaign mismatch.

## Proposal

1. Extend `_NoDotGit` in `studio/server.py` with `"sessions"` in `_BLOCKED_SEGMENTS` and `"simulation/knowledge.yaml"` in `_BLOCKED_PATHS` (matched by normalized path tail).
2. Add optional `?campaign=<name>` query parameter to `GET /api/jobs/{id}` and `POST /api/jobs/{id}/cancel` in `studio/routers/system.py`; when supplied and not equal to `job["campaign"]` (canonicalized), refuse with `409` before dequeuing.
3. Have `studio/static/js/core.js` (`runJob`/`pollJob`) capture the job's campaign from the submit path and pass `?campaign=<name>` on poll and cancel requests, surfacing `409` immediately instead of burning the retry budget.
4. Update `studio/API.md` to document both changes.

## Acceptance criteria

- [x] `/campaign-file` refuses `sessions/` and `simulation/knowledge.yaml` (including Windows trailing-dot/case forms) — pinned by `studio/tests/test_hardening.py`
- [x] `GET /api/jobs/{id}` and `POST /api/jobs/{id}/cancel` refuse mismatched `?campaign=` with 409 without cancelling the job, while omitting `campaign` still works — pinned by `studio/tests/test_job_queue.py`
- [x] Frontend `runJob`/`pollJob` sends `?campaign=` on poll and cancel and surfaces 409 immediately — pinned by `studio/tests/js/test_job_campaign_scope.cjs`
- [x] `studio/API.md` documents the query scope and blocked paths

## Implementation notes (2026-12-23)

Finished from the 2026-12-21 WIP lane (`17b89cd`): fixed a test bug in `studio/tests/js/test_job_campaign_scope.cjs:79` where `setTimeout` instead of `realSetTimeout` allowed Node to exit early before running the assertions and Test 2, tightened the campaign regex in `core.js:137` to `[^/?]+`, updated `studio/API.md`, and verified `test_hardening.py`, `test_job_queue.py`, `test_job_campaign_scope.cjs`, `test_api_doc.py`, and `ruff`.

**Follow-up, 2026-12-23 — the merge was red on the fast tier.** The
lane was merged on those targeted tests; the first whole-repo
`python run-tests.py` afterwards failed five JS suites:
`studio-js-design-restore`, `-failure-honesty`, `-job-cancel-honesty`,
`-maps-seed` and `-sessions-staging`. Their fetch stubs anchor the job
routes at end-of-string (`/\/api\/jobs\/j1$/`), so the scoped poll and
cancel URLs got the stub's loud 404 and each suite failed on its own next
assertion: a done toast reading "World generation failed", a finished job
that never filled the panel, a cancelled job reported as a failure, a 409
refusal that never arrived. The product was right — the Playwright e2e
passed against the real server, and all five went green with no product
JS touched. Each mock now requires the scope for the campaign its test
runs as (`…j1\?campaign=testvale$`, `…/cancel\?campaign=testvale$`),
which is stricter than before: the route only answers when the watch
sends that campaign. The lesson is the one `docs/WORKFLOW.md` already
states — the fast tier for the WHOLE repo, not the touched files.

# 90 — `main` red for 19 pushes: lint fails first, and CI only ever ran on `main`

**Status:** completed (2026-12-21; CI run 50704093265 green on all four legs)
**Priority:** P2 — the repo's only automated check has reported nothing since 2026-10-27, and `release.yml`'s verify job runs the same lint, so no release can be cut
**Area:** `studio/doctor.py`, `studio/tests/test_lock_flag_hygiene.py`, `studio/tests/test_review_fixes.py`, `studio/tests/test_simulation.py`, `.github/workflows/ci.yml`, `docs/WORKFLOW.md`
**Found by:** CI history review 2026-12-20

## Problem

1. Every `ci` run on `main` since 2026-10-27T15:01Z has failed — 19 of 19 on
   2026-12-03. The last 14 died at the lint step (four ruff 0.16.9
   findings, three of them unused imports/variables in tests) on all four
   legs, so the fast tier never ran on those commits, the tickets 71–88
   hardening among them. The same lint is `release.yml`'s `verify` job, so
   no release can be cut while `main` is 22 commits ahead of v0.1.1 (the
   payload `update.cmd` has delivered 11 times).
2. The first five pushes that day passed lint and failed only on the
   Windows legs — that is ticket 89.
3. `ci.yml` triggers on `push` to `main` only. WORKFLOW.md's "merge only
   with the fast tier green on the lane" was a local-only promise: a run
   that starts on `main` can only report, after the fact.
4. No `concurrency` block: those 19 pushes each ran four legs, and none was
   ever cancelled by the next push.
5. WORKFLOW.md's lint line lists a narrower target set than CI enforces
   (`verification/check.py`, `release/build_release.py` and
   `setup-tools.py` were missing).

## Proposal

1. Fix the four findings — an f-string with no placeholder in
   `studio/doctor.py:783`, an unused `real_timer` in
   `test_lock_flag_hygiene.py:439`, and an unused function-local
   `import spine` in `test_review_fixes.py:651` and
   `test_simulation.py:303`. None is load-bearing.
2. `ci.yml`: `push` on every branch (tags excluded — `release.yml` owns
   them), `pull_request`, `workflow_dispatch`; and
   `concurrency: { group: ci-${{ github.ref }}, cancel-in-progress: true }`.
3. WORKFLOW.md: the lint line names the targets CI enforces, and the CI
   paragraph says where CI runs and that the `update.cmd` legs run on
   Windows only.

## Acceptance criteria

- [x] CI's exact lint command exits 0 — `ruff check agentic-simulator/src agentic-simulator/tests studio dnd-mapping/src verification/check.py release/build_release.py setup-tools.py run-tests.py` (ruff 0.16.9, 2026-12-20)
- [x] The three touched test files pass with no assertion edited (41 passed)
- [x] `ci.yml` has no `branches: [main]` filter and defines the concurrency group with `cancel-in-progress: true`; `docs/WORKFLOW.md` names the lint targets CI enforces — verified directly in the files
- [x] A `ci` run is green on all four legs — [50704093265](https://github.com/seandmatthews/dnd-campaign-generator/actions/runs/50704093265) (2026-12-21), the first fully green run since 2026-10-27; it needed ticket 89 for the Windows ones

## Implementation notes (2026-12-20)

- Landed as proposed. The diff is four lines in four files, with no
  line-ending churn.

Found on the way, deliberately not done here — each is its own ticket if
taken:

- `ci.yml` installs `httpx==0.28.1 pytest==9.1.1` by hand, "in sync with the
  lock". `uv.lock` already pins those and the runtime dependencies exactly
  (a fresh pip install on 2026-12-20 pulled pydantic 2.14.4 where the lock
  says 2.13.5). `uv sync --locked`, as `dcg-avtt-integration` does, removes
  the by-hand sync; ruff would need to join the lock's dev group.
- `studio/tests/test_setup_tools.py`: nine tests fail, rather than skip,
  when `node` is absent (`run-tests.py`'s JS suites skip with a note).
- `studio-e2e` failed on 4 of the 10 Windows legs on 2026-12-03 while the
  same suite passed on the other six — flaky. Look for it once the legs are
  green for every other reason.

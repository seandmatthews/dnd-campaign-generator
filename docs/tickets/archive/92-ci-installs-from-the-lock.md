# 92 — CI installs from the lock: setup-uv, ruff in the dev group, setup-tools skips without node

**Status:** completed (2026-12-23)
**Priority:** P2 — CI tests a dependency set that differs from the locked
one it claims to mirror, and the linter CI enforces is installed nowhere
a developer works
**Area:** `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml`,
`.github/workflows/release.yml`, `studio/tests/test_setup_tools.py`,
`studio/tests/test_build_release.py`
**Found by:** ticket 90's "found on the way, deliberately not done here"
list (2026-12-20)

## Problem

1. `ci.yml` installed the test dependencies by hand — `pip install -r
   studio/requirements.txt httpx==0.28.1 pytest==9.1.1` (ci.yml:56-64) —
   plus a separate `pip install ruff==0.16.9` in the lint step
   (ci.yml:78-81); `release.yml` did the same in one line
   (release.yml:35-38). The step comment claimed pytest + httpx "match
   the uv.lock dev group (keep in sync when the lock moves)" — a by-hand
   sync with no mechanism behind it. `uv.lock` already pins those and the
   runtime dependencies exactly, and ticket 90 measured a fresh pip
   install (2026-12-20) pulling pydantic 2.14.4 where the lock says
   2.13.5: CI tested a dependency set that differs from the locked one.
2. `ruff` was not in the lock's dev group (pyproject.toml:24-28), so
   `uv sync` never gave a developer the linter CI enforces — on the
   maintainer's machine ruff was installed nowhere, which is how four
   lint findings sat on `main` unnoticed from 2026-10-27 to 2026-12-20
   (ticket 90).
3. `studio/tests/test_setup_tools.py`: nine tests FAIL, rather than
   skip, when `node` is absent (reproduced 2026-12-20: 9 failed, 5
   passed with node off PATH). All nine drive `setup_tools.main()`,
   whose prerequisite check (setup-tools.py:400-411) prints "missing
   prerequisites" and returns 1, so assertions like
   `main(["--check"]) == 0` die on it — while `run-tests.py`'s JS
   suites SKIP with a note in the same situation (run-tests.py:100-101).

## Proposal

1. `pyproject.toml`: add `ruff==0.16.9` to the dev group — pinned
   exactly, not a range, because lint findings can differ across ruff
   versions and CI enforces this one. Regenerate `uv.lock` with real uv;
   `uv lock --check` must pass.
2. `ci.yml` and `release.yml`: replace the by-hand pip installs with the
   uv path — setup-uv pinned by commit SHA with the human-readable
   release in a trailing comment (ticket 67's rule: a major tag is a
   movable pointer; bump comment and SHA together), then `uv lock
   --check`, `uv sync --locked`, lint via `uv run --locked ruff check`
   on the same targets, tests via `uv run --locked python run-tests.py`.
   Pass the matrix/job's python version to setup-uv's `python-version`
   input (it sets `UV_PYTHON`) so the interpreter the venv gets is the
   one the leg selects, explicitly. Keep every existing step's intent:
   the Windows-first matrix, the concurrency block, setup-python,
   setup-node, the browser-E2E npm ci + playwright install step, and
   release.yml's app-payload job unchanged.
3. `studio/tests/test_setup_tools.py`: the nine main-driving tests skip
   with a note when node is absent — the note `run-tests.py` uses,
   "node not found on PATH" — pinned by a test that monkeypatches
   `shutil.which` to return None and asserts both the skip and that
   every main-driving test carries the skip.

## Acceptance criteria

- [x] `uv.lock` carries ruff 0.16.9 in the dev group; `uv lock --check`
      exits 0 — output pasted in Implementation notes
- [x] `uv sync --locked` succeeds in the working tree and the synced
      env's fast tier is green — pasted
- [x] Neither workflow contains a by-hand `pip install` of a pinned
      test/lint dependency, and each pins setup-uv by commit SHA with
      the version in a trailing comment — verified directly in the files
- [x] `test_setup_tools` skips, with a note, when node is absent —
      pinned by `studio/tests/test_setup_tools.py::
      test_main_driving_tests_skip_without_node`

## Implementation notes (2026-12-20)

Landed this commit. Proof, all with uv 0.14.0 in the working tree:

- `uv lock --check`: `Resolved 27 packages in 1ms`, exit 0; the lock
  carries `ruff 0.16.9` in the dev group (27 packages, was 26).
- `uv sync --locked`: `Checked 26 packages in 4ms` — the locked set
  (pydantic 2.13.5, httpx 0.28.1, pytest 9.1.1, ruff 0.16.9).
- `uv run --locked ruff check <CI's exact targets>`: `All checks
  passed!`
- `uv run --locked python run-tests.py`: full fast tier green (see the
  commit message for the suite table).
- `test_setup_tools.py` with node on PATH: 15 passed. With node off
  PATH: 6 passed, 9 skipped — every skip annotated `node not found on
  PATH`.

Deviations and co-changes, each deliberate:

- The workflows are NOT yet proven in GitHub Actions — nothing on this
  lane can run Actions. Verified locally only: both files parse as YAML;
  every command each step runs was executed by hand (the tails above);
  the `run:` bodies are plain commands with no shell-special characters,
  safe under windows-latest's default shell (pwsh). The first push of
  this lane must be watched green on all four legs before merge
  (AGENTS.md now requires that of every pushing session).
- uv 0.14.0 rewrote `uv.lock`'s format `revision` 3 → 5 (any rewrite
  with a current uv raises the revision). Backwards-compatible: uv
  reads newer revisions within lockfile version 1 by ignoring unknown
  fields, and setup-uv installs latest uv in CI anyway.
- `studio/tests/test_build_release.py::test_ci_actions_are_sha_pinned`
  asserted ci.yml carries exactly three actions; setup-uv makes four.
  The count and its comment changed; the test's logic did not.
- 2026-12-23 verification pass: fixed broken CI badge markdown in `README.md:1` (added `!` and workflow link), re-verified `uv lock --check` (`Resolved 27 packages in 1ms`, exit 0), `ruff 0.16.9` clean, and `test_setup_tools.py` + `test_build_release.py` (31 passed). GitHub Actions legs remain to be watched on next push.

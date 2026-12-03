# 75 — Release builder, `setup-tools.py`, CI workflows, and repo hygiene fixes

**Status:** completed (2026-12-03)
**Priority:** P1 — full local release builds leak developer's private `llm.env` key into `CampaignStudio-app-*.zip`; `7zSD.sfx` has no SHA256 pin; `setup-tools.py` skips commit verification on retry; `release.yml` deletes assets before upload
**Area:** `release/build_release.py`, `setup-tools.py`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `pyproject.toml`, `uv.lock`, `run-tests.py`, `dnd-mapping/worlds/candidates/`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Private `llm.env` key leaked into `CampaignStudio-app-*.zip` (`release/build_release.py:207-223, 478-499, 1286-1305`):**
   - `build_stage()` writes the developer's live API key to `STAGE / "llm.env"` in a full local build, and `payload_plan()` places `llm.env` into `plan["app"]`, directly contradicting the docstring promise (*"never a key"*).
2. **Unverified `7zSD.sfx` executable stub & `build_release.py` packaging/security holes (`build_release.py:105-126, 259-265, 302-349, 403-445, 464-468, 683, 1166-1171, 1246`):**
   - `lzma*.7z` and the extracted `7zSD.sfx` PE binary embedded into every `.exe` have no SHA256 verification.
   - `kill_parked_chains()` interpolates `str(tdir)` directly into PowerShell `-like '*...*'` (injection on `'`/`[`/`*`, and line 683 passes `dest.parent`, killing unrelated processes).
   - `IGNORE_BASE` fails to exclude `verification/findings/` (private prose excerpts), `dnd-mapping/worlds/raw/`, `verification/tests/`, `dnd-mapping/tests/`, or stray `.env`/`*.log`/`*.tmp`/`*.bak`, and `--campaigns` copies raw trees without `export_campaign.EXCLUDES`.
   - `--app-payload-only` needlessly downloads rolling `7zr.exe` (coupling GitHub Releases to `7-zip.org`), `verify_update()` omits `CreateFileW.restype = ctypes.c_void_p` (truncating 64-bit Windows HANDLEs), and `pip install` installs unpinned transitive deps.
3. **`setup-tools.py` supply-chain bypasses (`setup-tools.py:147-165, 301-335, 410-419`):**
   - When `_verify_pinned_commit(d)` fails on a moved FMG tag, the untrusted clone stays on disk; the next run sees `(d / ".git").is_dir()` and **skips `_verify_pinned_commit(d)`**, installing the tampered commit (same skip on failed `settlemaker` checkout; drifted FMG exits `0` on normal run).
   - `settle_apply()` runs `npm install` without `--ignore-scripts`; neither tool uses `npm ci`; `--check` never verifies `SETTLE_REV` or `SHARP_PIN`; and line 319 (`doc.get("dependencies", {})`) drops `"sharp"` if `"dependencies"` is absent.
4. **CI/CD, dependency drift, test harness, and leaked git artifacts:**
   - `.github/workflows/ci.yml` omits `permissions: contents: read`, uses Node 22 while `build_release.py` bundles Node 24, and omits `verification/`, `release/build_release.py`, and `setup-tools.py` from `ruff check`.
   - `.github/workflows/release.yml` edits the release body and **deletes existing `CampaignStudio-app-*` assets before uploading replacements** (breaking `update.cmd` on upload failure), runs no tests/lint, grants workflow-level `contents: write`, and downloads the ZIP to `probe.7z`.
   - `pyproject.toml` (`0.1.1`) drifted from `uv.lock` (`0.1.0`) and `studio/server.py` (`0.1.0`); `httpx` (test-only) is in runtime `dependencies`; `run-tests.py` prints skip notes before running and omits skipped suites from the summary while hardcoding all 24 JS tests; and synthetic e2e artifact `dnd-mapping/worlds/candidates/world-uie2e9-e2e9.yaml` is committed in tracked git space.

## Proposal

1. `release/build_release.py`:
   - Exclude `llm.env` from `plan["app"]` unconditionally (only the explicit friend-bundle `.exe` with a key carries `llm.env`; `CampaignStudio-app-*.zip` is always keyless — update `test_payload_plan.py`).
   - Add SHA256 pins for the LZMA SDK archive and extracted `7zSD.sfx` (re-verifying cached copies).
   - Pass target path via env var in `kill_parked_chains()` with literal `.Contains()` matching scoped to the exact temp/dest dir (never `dest.parent`).
   - Tighten `IGNORE_BASE` (exclude `findings`, `raw`, `tests`, `llm.env*`, `*.log`, `*.bak`, `*.tmp`) and filter `--campaigns` through `export_campaign.excluded()`.
   - Skip `7zr.exe` download in `--app-payload-only`; set `k32.CreateFileW.restype = ctypes.c_void_p` and check `INVALID_HANDLE_VALUE`.
2. `setup-tools.py`:
   - Always run `_verify_pinned_commit()` on every `fmg_apply()` run (even when `.git` already exists), delete or refuse mismatched clones, and refuse/re-checkout drifted repos instead of exiting `0`.
   - Verify `SETTLE_REV` and `SHARP_PIN` in `settle_done()`/`STEPS` freshness; pass `--ignore-scripts` for `settlemaker`; use `doc.setdefault("dependencies", {})`.
3. CI/CD, deps, and `run-tests.py`:
   - Add `permissions: contents: read` to `ci.yml`, align Node 24, and include `verification/check.py`, `release/build_release.py`, `setup-tools.py` in `ruff check`.
   - In `release.yml`, run the fast test suite before publishing, scope `contents: write` to the publish job, use `gh release upload --clobber` (or upload-then-prune old names) instead of deleting before uploading, and rename `probe.7z` → `probe.zip`.
   - Re-sync `pyproject.toml` / `uv.lock` / `server.py` version, move `httpx` to dev deps (keeping `studio/requirements.txt` aligned), auto-discover `studio/tests/js/test_*.cjs` in `run-tests.py` and surface skipped suites in the summary, and remove tracked e2e artifact `dnd-mapping/worlds/candidates/world-uie2e9-e2e9.yaml`.

## Acceptance criteria

- [x] `payload_plan()` never places `llm.env` into `app`, and `pack_app_zip()` produces a keyless zip even after a keyed local stage — pinned by `studio/tests/test_payload_plan.py::test_app_payload_never_carries_llm_env`
- [x] `build_release.py` verifies `7zSD.sfx` SHA256, skips `7zr.exe` in `--app-payload-only`, and excludes `verification/findings/` and campaign noise — pinned by `studio/tests/test_build_release.py::test_release_security_and_exclusions`
- [x] `setup-tools.py` re-verifies pinned commits even when `.git` already exists, verifies `SETTLE_REV`/`SHARP_PIN` in `--check`, and uses `--ignore-scripts` — pinned by `studio/tests/test_setup_tools.py::test_pinned_commit_verified_on_existing_clone`
- [x] `run-tests.py` auto-discovers `studio/tests/js/test_*.cjs` and lists skipped suites in the summary; `uv.lock` version matches `pyproject.toml` — pinned by `studio/tests/test_system.py::test_version_lock_and_test_discovery`
- [x] `ci.yml` defines `permissions: contents: read` and `release.yml` never deletes existing release assets prior to uploading replacements — verified directly in workflow files

## Implementation notes (2026-12-03)

- **`release/build_release.py`:**
  - Excluded live key files (`llm.env`, `llm.env.*` except `llm.env.example`) from `payload_plan()` unconditionally; updated `stage_files(root=None)` to resolve `STAGE` dynamically, `verify_payload_sets()` to assert keyless `app` and compare against `full - key_files`, and `verify_app_over_full()` to skip key files in `app_surface()`.
  - Added `LZMA_SDK_PINS`, `SFX_RAW_SHA256`, and `SFX_PATCHED_SHA256` SHA256 pins verified in `ensure_cache(full=True)` on both cached reuse and fresh extraction; made `ensure_cache(full=False)` skip `7zr.exe` and all downloads in `--app-payload-only`.
  - Replaced PowerShell `-like` string interpolation in `kill_parked_chains()` with `CS_KILL_TARGET` env var + literal case-insensitive `.IndexOf()`, scoped `verify_app_over_full` cleanup to `dest` (not `dest.parent`), set `CreateFileW.restype = ctypes.c_void_p` + `INVALID_HANDLE_VALUE` check in `verify_update()`.
  - Tightened `IGNORE_BASE` to exclude `findings`, `raw`, `tests`, `.env`, `llm.env*`, `*.log`, `*.bak`, `*.tmp`, and added `_copy_campaign_tree()` filtering `--campaigns` through `export_campaign.excluded()`. Removed unused `socket` import and `stamp` variable for `ruff check`.
- **`setup-tools.py`:**
  - Re-verifies pinned commits (`FMG_REV` and `SETTLE_REV`) on every `fmg_apply()` / `settle_apply()` run even when `.git` already exists, removing untrusted fresh clones before exiting.
  - Added `settle_freshness()` checking `SETTLE_REV` and `SHARP_PIN` in `STEPS`, switched `settle_apply()` to `doc.setdefault("dependencies", {})` and `npm install --ignore-scripts`, and made non-`--check` runs exit `1` on drifted checkouts instead of printing `[done]`.
- **Workflows, version/dependency hygiene, `run-tests.py`, and full-tier fixes:**
  - Added `permissions: contents: read`, Node 24, `httpx==0.28.1` test dep, and `verification/check.py release/build_release.py setup-tools.py run-tests.py` to `.github/workflows/ci.yml`.
  - Split `.github/workflows/release.yml` into read-only `verify` (ruff + `run-tests.py`) and job-scoped `contents: write` `app-payload`, uploading the new asset with `--clobber` and updating the body BEFORE pruning stale `CampaignStudio-app-*` assets, and renamed `probe.7z` → `probe.zip`.
  - Synced `uv.lock` and `studio/server.py` (`system.install_version()`) to `0.1.1`; moved `httpx` to dev deps across `pyproject.toml`, `uv.lock`, `studio/requirements.txt`, `studio/doctor.py`, and `studio/README.md`; removed tracked e2e artifact `dnd-mapping/worlds/candidates/world-uie2e9-e2e9.yaml` and its row in `index.md`.
  - Refactored `run-tests.py` to auto-discover `studio/tests/js/test_*.cjs` without import-time output and list skipped suites in `=== summary ===`.
  - Full-tier verification via `run-tests.py` also caught and fixed: preserving `manifest.json` in `publication._retry_snapshot()` when a recovered transaction has an unreceipted `idempotency_key` (restoring idempotent retry after crash recovery), updating 3 unit tests + 3 Playwright E2E specs + `llm_stub.py` for Tickets 81/82/83/85 behavior changes, and removing minor `ruff` F401/F841 hits in `verification/check.py` and `studio/tests/test_llm_config.py`.

# 78 — Fix canon/spine/jobs/engines locking races, Windows encoding, and subprocess lifecycle

**Status:** completed (2026-12-02)
**Priority:** P1 — `canon._git()` crashes on Windows UTF-8 output; `canon.snapshot()` runs outside locks; `ENGINE_LOCK` deadlocks on unlock error; `.bak` crash window corrupts `state.yaml`; jobs/engines race and leak orphans
**Area:** `studio/canon.py`, `studio/spine.py`, `studio/jobs.py`, `studio/engines.py`, `studio/job_history.py`, `studio/routers/common.py`, `studio/routers/table.py`, `studio/routers/maps.py`, `studio/routers/campaigns.py`, `studio/routers/simulation.py`, `studio/server.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **`canon.py` Windows crash, init race, locale bug, and unlocked callers (`studio/canon.py:57-83, 149-180`, `routers/table.py:78-101`, `routers/common.py:114-127`, `routers/maps.py:494-510`, `routers/campaigns.py:36-40`):**
   - `canon._git()` calls `subprocess.run(..., text=True)` without `encoding="utf-8", errors="replace"` — any UTF-8 byte undefined in Windows `cp1252` (e.g. `”`) raises unhandled `UnicodeDecodeError`, crashing `accept_locked()` with 500 *after* publishing canon.
   - `_ensure_repo()` runs *outside* `_SNAPSHOT_LOCK` (racing concurrent first-time `git init`/`git config`) and skips identity check on pre-existing `.git` repos; `_SNAPSHOT_LOCK` has no cross-process lock (colliding with CLI snapshots on `.git/index.lock`); and `"nothing to commit"` check omits `LC_ALL=C` (failing on non-English git installs).
   - `table.py`, `common.ensure_entities_migrated`, `maps.ensure_site_slugs`, and `campaigns.create_campaign` call `canon.snapshot()` *after* releasing the campaign lock.
2. **Sticky permanent lock disablement (`studio/spine.py:179-185`):**
   - Any single transient Windows `OSError` (e.g. AV sharing violation) on `open(lock_path)` sets `self._no_file_lock = True`, permanently disabling cross-process locking for that campaign until server restart.
3. **`jobs.py` & `job_history.py` thread races, queue splitting, GC, and read-path mutations (`studio/jobs.py:135-140, 237-301, 312-351, 376-429`, `studio/routers/common.py:168-206`, `studio/job_history.py:56-105`):**
   - `job["status"] = "running"` (`line 266`) mutates under `self.mu` instead of `_LOCK`; racing `cancel()` and `_drain()` error handling can produce `status="cancelled"` with `error != None` and corrupt `_finish_seq`.
   - `release()` runs before `self.current = None` without nested `try/finally` (`lines 270-273`), permanently wedging `self.current` if `release()` raises.
   - `jobs.py` and `submit_campaign_job` do not canonicalize campaign names (`spine.canonical_name`), splitting queues on case/dot aliases.
   - GC sorts by `started` instead of `_finish_seq` (evicting just-finished long jobs) and skips cancelled/errored jobs; `take_turn()` undercounts wall wait by up to 2×; `job_history._root()` mutates disk on read paths (even creating orphan folders for nonexistent campaigns) and `record()` accepts `NaN`/`Infinity`.
4. **`engines.py` deadlock, `.bak` crash window, watchdog race, frozen globals, and orphaned children (`studio/engines.py:62-63, 83-139, 313-406, 501-518, 612-640, 709-754, 835-867, 974`, `studio/server.py:109-140`, `routers/simulation.py:535-538`):**
   - `engine_lock_logged()` runs `spine.release_file_lock(home)` before `ENGINE_LOCK.release()` without nested `try/finally` — an unlock `OSError` deadlocks `ENGINE_LOCK` permanently.
   - `.week-run-flag` is written *before* `copy_state_in()`, which copies `state.yaml.bak` non-atomically (`shutil.copy2`), so a crash makes next boot overwrite intact `state.yaml` with a stale/truncated `.bak`; `restore_interrupted_week()` runs without acquiring `ENGINE_LOCK` or the cross-process lock; `copy_file_atomic()` uses a fixed `.tmp` name and leaks it on error.
   - Watchdog timer in `_run()` is unsynchronized with `proc.wait()` (PID-reuse kill hazard + false `rc=124` timeout on `rc=0`), `taskkill` has no timeout, `proc.stdout` isn't closed, and `server.py` lifespan has no shutdown hook to cancel queued jobs or terminate live child subprocesses.
   - `ENGINE_HOME`, `CHRONICLE_HOME`, and `WEEK_TIMEOUT` freeze at import time (`WEEK_TIMEOUT` also hardcodes `factions=5`), `RUN_LINE_CAP = 4000` can drop early `HOLDS` lines, `proposal_failed` is a list vs `scheduler_held` set, `chronicle_meta()` ties on 15.6ms `st_mtime`, `yaml.safe_load` is uncaught, `shutil.which("node")` returns `.cmd` shims (`WinError 193`), and `_HolderTrackingLock` sets `_holder` after `acquire()`.

## Proposal

1. `canon.py` & callers: pass `encoding="utf-8", errors="replace"` and `LC_ALL=C` in `_git()`; move `_ensure_repo()` (with identity check on existing repos) inside `_SNAPSHOT_LOCK` plus a cross-process lock file (`campaigns/.locks/.git-snapshot.lock`); move `canon.snapshot()` inside the campaign lock in `table.py`, `common.py`, `maps.py`, `campaigns.py`.
2. `spine.py`: retry transient `open()` `OSError` briefly and fall back for that single acquisition without setting a permanent sticky `self._no_file_lock = True` (only disable on persistent `EACCES`/`EROFS` or log per failure).
3. `jobs.py`, `common.py`, `job_history.py`: canonicalize campaign names at `submit_campaign_job`/`_queue`/`queue_snapshot`/`running_jobs`/`last_finished`; guard all `job["status"]` mutations under `_LOCK` with atomic status checks in `cancel()`; wrap `release()` and `self.current = None` in nested `try/finally`; sort GC by `_finish_seq` and run GC on cancel/pre-run error; measure `take_turn()` wait with `time.monotonic()`; make `job_history._load()` never create directories on read and validate finite durations in `record()`.
4. `engines.py` & `server.py`:
   - Nest `try/finally` in `engine_lock_logged()` so `ENGINE_LOCK.release()` always runs.
   - Atomically back up `state.yaml` to `state.yaml.bak` (using `mkstemp` in `copy_file_atomic()` with error cleanup) *before* atomically writing `.week-run-flag`; acquire `ENGINE_LOCK` + cross-process home lock in `restore_interrupted_week()`.
   - Synchronize `_run()`'s watchdog with a lock/event (`exited` flag checked before `_kill()` and before setting `timed_out`), add `timeout=15` to `taskkill`, close `proc.stdout` in `finally`, track active child PIDs, and add a `server.py` lifespan shutdown hook calling `jobs.cancel_queued()` and terminating active child processes.
   - Resolve `engine_home()`, `chronicle_home()`, and `week_timeout_s(factions=...)` at call time; track `HOLDS` / `proposal_failed` (deduplicated set) during streaming rather than post-cap `lines`; rank `chronicle_meta()` by `(week, rerun_suffix, name)`; catch `yaml.YAMLError`; skip `.cmd`/`.bat` in `node_executable()` (or handle cleanly); fix `_HolderTrackingLock` holder visibility; add `encoding="utf-8", errors="replace"` in `fmg_checkout_version()`.

## Acceptance criteria

- [x] `canon._git()` handles non-cp1252 UTF-8 output without raising, passes `LC_ALL=C`, and runs `_ensure_repo()` inside `_SNAPSHOT_LOCK` — pinned by `studio/tests/test_snapshot_policy.py::test_canon_utf8_locale_and_init_locking`
- [x] `CampaignLock` recovers cross-process file locking after a transient `open()` `OSError` — pinned by `studio/tests/test_lock_flag_hygiene.py::test_campaign_lock_transient_open_error_not_sticky`
- [x] `jobs.py` canonicalizes campaign queues, keeps `self.current` clean when `release()` raises, prevents cancel/error overwrite, and sorts GC by `_finish_seq`; `job_history.estimate()` creates no directories on read — pinned by `studio/tests/test_job_queue.py::test_queue_canonicalization_release_error_and_gc`
- [x] `engine_lock_logged()` releases `ENGINE_LOCK` even when `release_file_lock()` raises; `.bak` is written atomically before `.week-run-flag`; watchdog never marks an exited `rc=0` process timed out — pinned by `studio/tests/test_lock_flag_hygiene.py::test_engine_lock_deadlock_bak_order_and_watchdog`
- [x] `table.py`, `common.ensure_entities_migrated`, `maps.ensure_site_slugs`, and `campaigns.create_campaign` snapshot inside the campaign lock — pinned by `studio/tests/test_lock_flag_hygiene.py::test_snapshots_run_inside_campaign_lock`

## Implementation notes (2026-12-02)

- `studio/canon.py` + callers (`routers/table.py`, `routers/common.py`, `routers/maps.py`, `routers/campaigns.py`):
  - Passed `encoding="utf-8", errors="replace"` and `LC_ALL=C` in `_git()`.
  - Moved `_ensure_repo()` (with identity verification on pre-existing `.git` repos too) inside `_SNAPSHOT_LOCK` plus a cross-process `.locks/.git-snapshot.lock` file lock.
  - Moved `canon.snapshot()` inside the campaign lock in `_spawn_publisher()`, `ensure_entities_migrated()`, `ensure_site_slugs()`, and `create_campaign()`.
- `studio/spine.py`:
  - Retried transient `open()` `OSError` in `CampaignLock._acquire_file()` and degraded for that acquisition only without setting sticky `_no_file_lock = True`.
- `studio/jobs.py`, `studio/routers/common.py`, `studio/job_history.py`:
  - Canonicalized campaign names in `submit()`, `submit_queued()`, `_queue()`, `running_jobs()`, `queue_snapshot()`, `last_finished()`, and `submit_campaign_job()`.
  - Unified lock order (`_LOCK -> q.mu`) across `cancel()`, `_drain()`, and `queue_snapshot()`, making cancel vs pre-run error atomic, wrapping `release()` / `self.current = None` in nested `try/finally`, sorting GC by `_finish_seq`, and measuring `take_turn()` wall time via `time.monotonic()`.
  - Made `job_history._load()` read-only (no directory creation on reads) and rejected non-finite/negative durations in `record()` and `_scaled_seconds()`.
- `studio/engines.py`, `studio/routers/simulation.py`, `studio/server.py`:
  - Made `_HolderTrackingLock` atomic via a single `threading.Condition`, nested `try/finally` in `engine_lock_logged()`, locked `restore_interrupted_week()` with `ENGINE_LOCK` + cross-process home lock, and wrote `state.yaml.bak` atomically (`mkstemp` in `copy_file_atomic()`) before atomically writing `.week-run-flag`.
  - Synchronized `_run()` watchdog against exit (`exited` + `proc.poll()`), bounded `taskkill` with `timeout=15`, closed `proc.stdout` in `finally`, tracked active child processes, and added a `server.py` lifespan shutdown hook to cancel queued jobs and terminate live subprocesses.
  - Added call-time `engine_home()`, `chronicle_home()`, and `week_timeout_s(factions=...)`; added `_TickStreamObserver` for streaming `HOLDS` / deduplicated `proposal_failed` / LLM meter; ranked `chronicle_meta()` by `(week, rerun_suffix, mtime, name)`; caught `yaml.YAMLError`; skipped `.cmd`/`.bat` shims in `node_executable()`; added UTF-8 decoding in `fmg_checkout_version()`.
- Verified with 103 passed tests across `test_snapshot_policy.py`, `test_lock_flag_hygiene.py`, `test_job_queue.py`, `test_run_timeouts.py`, `test_data_root.py`, `test_week_staging.py`, and `test_forecast.py`.

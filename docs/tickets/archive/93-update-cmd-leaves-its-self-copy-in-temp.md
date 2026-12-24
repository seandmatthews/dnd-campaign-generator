# 93 — `update.cmd` leaves its staging copy in `%TEMP%` forever

**Status:** completed (2026-12-23)
**Priority:** P3 — hygiene: one junk folder per run, on every machine, forever
**Area:** `release/templates/update.cmd`, `studio/tests/test_update_cmd.py`
**Found by:** ticket 89's Implementation notes (2026-12-21); verified 2026-12-20

## Problem

`update.cmd` stages a copy of itself in
`%TEMP%\cs-update-self-%RANDOM%-%RANDOM%` and never removes it. The copy is
the point (`release/templates/update.cmd:23-34`): the script transfers
control to it without `call` so that step 7's `robocopy /MIR` can overwrite
the install's own update.cmd while the interpreter is executing — the
mid-run self-overwrite fix from ticket 74. But every exit path (`:ok`,
`release/templates/update.cmd:319-321`; `:fail`,
`release/templates/update.cmd:323-325`) removes only `%WORK%` — the staging
folder stays.

Verified against this checkout (2026-12-20): running the existing
end-to-end legs `test_already_current_is_a_polite_noop` and
`test_update_cmd_tag_validation_self_copy_and_partial_recovery` with TEMP
pointed at a scratch dir left one `cs-update-self-*` folder per update.cmd
invocation — 5 runs, 5 folders, each holding the staged update.cmd:

    cs-update-self-27267-7195
    cs-update-self-27270-17944
    cs-update-self-27274-28692
    cs-update-self-27280-17421
    cs-update-self-27283-28169

One folder per run, on every machine that ever ran the updater — ticket 89
counted 82 from one day of running the suite.

## Proposal

1. Keep the staging mechanism exactly as it is. The reason for the copy —
   surviving the `/MIR` self-overwrite — must keep holding, so the copy
   still exists for the whole run and every robocopy step; only the exits
   change.
2. Remove the folder on every exit path:
   - the staging failure is the one path still executing from the ORIGINAL
     script (not from the folder it just made): a synchronous `rmdir` is
     safe there;
   - the work-dir refusal, `:fail`, and `:ok` all execute FROM the folder —
     a batch cannot delete the folder it is running from synchronously (the
     next line cmd.exe reads would be gone, so `exit /b` and the exit code
     would never run). Each detaches a one-shot deleter first:
     `start "" /b cmd /c` with a one-second ping beat, then `rmdir`. The
     path is passed by variable NAME (doubled percents), so the child
     expands it from its own environment and a hostile character in TEMP
     (`&`, from a username) cannot split the command line.
3. Pin with the suite's existing fixtures: after a successful update, after
   a refusal, and after the partial-recovery path, no `cs-update-self-*`
   folder remains under the TEMP the test used (tests point TEMP at a
   scratch dir; the delete is detached, so the pins poll briefly, bounded).

## Acceptance criteria

- [x] After a successful update no `cs-update-self-*` folder remains —
      pinned by
      `studio/tests/test_update_cmd.py::test_a_successful_update_leaves_no_self_copy_in_temp`
- [x] After a refusal (before the swap) none remains — pinned by
      `studio/tests/test_update_cmd.py::test_a_refusal_leaves_no_self_copy_in_temp`
- [x] After the partial-recovery path none remains — pinned by
      `studio/tests/test_update_cmd.py::test_the_partial_recovery_path_leaves_no_self_copy_in_temp`
- [x] The self-replacement reason still holds: the existing end-to-end legs
      `test_update_lands_the_new_app_and_never_touches_the_guarded` and
      `test_update_cmd_tag_validation_self_copy_and_partial_recovery` (whose
      payload replaces the install's update.cmd mid-run) pass unchanged
- [x] The drop mechanism is pinned in text shape — detached from the
      running copy, deferred path expansion, every staged-copy exit covered
      — pinned by
      `studio/tests/test_update_cmd.py::test_the_self_copy_drop_is_detached`

## Implementation notes (2026-12-23)

Finished from the 2026-12-21 WIP lane (`d848505`):
- Added `>nul 2>&1` redirections to `ping` and `rmdir` inside `:drop_self_copy` (`release/templates/update.cmd:353`) so transient AV locks do not leak stderr.
- Fixed `test_the_self_copy_drop_is_detached` (`studio/tests/test_update_cmd.py:575`) to slice from `\n:drop_self_copy` to `\n:unpack_payload` rather than matching the `:drop_self_copy` comment at line 28.
- Verified `pytest studio/tests/test_update_cmd.py -q` (19 passed on Windows) and `ruff 0.16.9` clean.

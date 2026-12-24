# 100 — the v0.1.2 updater and installer: a consent gate that falls through, a window that closes before it can be read, and what a reinstall wipes

**Status:** completed (2026-12-23)
**Priority:** P1 — one silent gate bypass (the consent prompt) and two silent wipes (the install log and an interrupted update's backup); the rest P2
**Area:** `release/templates/update.cmd`, `release/templates/install.cmd`, `release/templates/launch.cmd`, `release/README.md`, `studio/tests/test_update_cmd.py`, `studio/tests/test_release_seams.py`
**Found by:** the 2026-12-21 code review; landed with ticket 98 (same files — the ticket-98 padding depends on the exact bytes above its guards)

## Problem

Found in the release templates as of `79aad98`.

1. **P1 — the consent gate falls through on EOF.** `update.cmd` step 4
   asked with `choice /C YN /N` and gated on `if errorlevel 2` — that is
   "2 or more". `choice` returns `ERRORLEVEL 0` when stdin is closed or
   at EOF (verified live 2026-12-21, and pinned by the test below since
   2026-12-23) and when Ctrl+C is declined at the prompt (verified live
   2026-12-21), so 0 fell straight
   through to the download and the swap: an update with no keystroke
   agreeing to it. The step's own heading promises "no keystroke, no
   update".
2. **P1 — a full-exe reinstall wipes the install log and an interrupted
   update's backup.** `install.cmd`'s `robocopy /MIR` excluded only
   `llm.env` (and only once one was installed). Everything else on the
   dest side that the payload lacks is deleted, so a friend running a new
   exe lost `install-log.txt` — the only history of what the updater did —
   and `.update-backup\`, the snapshot a failed `update.cmd` leaves as the
   previous tree. Proven 2026-12-23 with the real robocopy against the
   pre-fix line, in both of its shapes: `install-log.txt kept=False`,
   `.update-backup kept=False`.
3. **P1 — the completion stamp is never checked.** Both scripts
   `copy /y "%…%\VERSION" "%DEST%\.install-complete" >nul` and ignore the
   exit code: on failure `install.cmd` logs "completion stamp written",
   and `update.cmd` deletes the backup and logs `update complete`.
   `install.cmd`'s fast path and `update.cmd`'s `Already at` both trust
   that file.
4. **P2 — a double-click closes before it can be read.** `update.cmd`
   never paused, so every `Updated to`, `Already at` and error message
   vanished with its window. And `launch.cmd` created the desktop
   shortcut through `powershell -Command` without
   `$ErrorActionPreference='Stop'`: a failed `CreateShortcut`/`Save` still
   exits 0, so `.shortcut-created` was stamped and the shortcut was never
   retried.
5. **P2 — `update.cmd` ignored `asset:` in the release body.** It took the
   first `CampaignStudio-app-*` asset. `release.yml` uploads a
   replacement, then rewrites the body, then prunes older assets; in that
   window the old asset and new one coexist and `Select-Object -First 1`
   could pair a new upload with the old hash — a loud but false "does not
   match the release's SHA256". Also not checked: that `%BACKUP%` is
   really gone after `rmdir` before a new snapshot is built into it, and
   `%UNPACK%` was not cleared between the two unpack attempts.
6. **P3 — copy that was no longer true.** `install.cmd` told a friend
   whose legacy move failed to run `python studio\doctor.py` (the
   installer's python is `runtime\python\python.exe`); it logged its
   "studio is running" refusal into `%DEST%\install-log.txt` even when
   `%DEST%` did not exist; `release/README.md` still described the unpack
   as `Expand-Archive` (ticket 89 replaced it).

## Proposal

Gate the consent positively, pause on every exit unless headless, check
every copy the scripts later trust, match the asset the body names, keep
what only the friend has across a reinstall, and fix the false copy. The
headless seam is the existing `STUDIO_NO_BROWSER` (every test and the
build's smoke set it); a double-click sets nothing.

## Acceptance criteria

- [x] A closed stdin at the consent prompt keeps the current install —
      pinned by
      `studio/tests/test_update_cmd.py::test_choice_eof_never_bypasses_consent_gate`
- [x] `install.cmd`'s own mirror line keeps `install-log.txt` and
      `.update-backup\` across a reinstall in both of its shapes, and
      still deletes everything else the payload lacks — pinned by
      `studio/tests/test_release_seams.py::test_install_cmd_mirror_line_keeps_the_log_and_an_interrupted_backup[first-install]`
      and `[upgrade]`
- [x] The excludes are in the template and the stamp copy is checked —
      pinned by
      `studio/tests/test_release_seams.py::test_install_cmd_preserves_an_installed_llm_env`
- [x] Every exit of `update.cmd` offers a pause unless `STUDIO_NO_BROWSER`
      is set — pinned by
      `studio/tests/test_update_cmd.py::test_interactive_pause_gated_on_studio_no_browser`
- [x] A real interactive run ends with exit 0 and no error after the
      pause — pinned by
      `studio/tests/test_update_cmd.py::test_an_interactive_update_pauses_before_the_self_copy_is_dropped`
- [x] The asset named by the release body is the one downloaded, with a
      stale asset listed first — pinned by
      `studio/tests/test_update_cmd.py::test_release_asset_matched_by_body_asset_name`
- [x] A failed shortcut creation is not stamped as done — pinned by
      `studio/tests/test_release_seams.py::test_launch_and_start_bat_hardening`
- [x] The bridge of ticket 98 pauses too, and its staged-copy exits keep
      ticket 93's contract — pinned by
      `test_interactive_pause_gated_on_studio_no_browser` and
      `test_the_self_copy_drop_is_detached`

## Implementation notes (2026-12-23)

- `choice` is gated `if not "%ERRORLEVEL%"=="1"`: only the `Y` key
  proceeds; `N`, EOF, a declined Ctrl+C, and a missing `choice` (9009)
  all keep the current install.
- The asset is matched by the body's `asset:` line
  (`(?m)^asset:\s*(\S+)`), then falls back to `CampaignStudio-app-*.zip`
  and `CampaignStudio-app-*` for a release whose body predates the line
  (v0.1.1's carries it).
- `install.cmd`: `/XF install-log.txt` always, `llm.env` appended only
  once an installed copy exists (the bare-name rule the existing
  real-robocopy legs pin), and `/XD "%DEST%\.update-backup"`. A stale
  `.update-backup` left by a reinstall is harmless: the next
  `update.cmd` clears it first thing once `.install-complete` matches.
- **A regression made and caught in this landing:** the pause was first
  placed after `call :drop_self_copy` at each staged-copy exit. Ticket
  93's deleter fires one ping beat later, so on a double-click it deleted
  the running script while the friend read "Press any key": seen live,
  exit code 1 and `The system cannot find the path specified.` after a
  good update. Every other leg sets `STUDIO_NO_BROWSER`, so nothing could
  see it; the new interactive leg exists for that reason, and the pause
  now precedes the call at all three exits.
- The real-robocopy leg reads `install.cmd`'s mirror line from the
  template and expands `%SRC%`, `%DEST%` and `%KEEP_KEY%` itself, so an
  edit to the line is what gets tested. Against the pre-fix line the same
  test deletes both the log and the backup.
- Ride-along named in the commit: `install.cmd`'s log line on the
  running-Studio refusal is guarded by `if exist "%DEST%"`.

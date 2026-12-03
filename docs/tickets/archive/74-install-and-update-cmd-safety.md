# 74 — Fix Windows batch data loss, RCE, self-overwrite, and path bugs

**Status:** completed (2026-12-02; 31/31 passed across `test_release_seams.py` and `test_update_cmd.py`)
**Priority:** P1 — `install.cmd` deletes legacy user campaigns on failed move; `update.cmd` has remote RCE, mid-run self-overwrite, and partial-update deadlock; `export.cmd` writes relative backups into program dir
**Area:** `release/templates/install.cmd`, `release/templates/update.cmd`, `release/templates/launch.cmd`, `release/templates/export.cmd`, `studio/start.bat`, `studio/tests/test_release_seams.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **`install.cmd` `/XD` typo permanently deletes legacy campaigns (`release/templates/install.cmd:10-12, 58-69, 88`):**
   - `DEST` has no trailing backslash, yet line 88 runs `robocopy "%SRC%." "%DEST%" /MIR /XD "%SRC%campaign-data" "%DEST%campaigns" ...`. `"%DEST%campaigns"` expands to `...\Campaign Studiocampaigns`, so if the legacy `move` fails or is skipped, `/MIR` deletes `%DEST%\campaigns`. Line 88 also omits `"%DEST%\campaign-data"` from `/XD`.
2. **`update.cmd` remote RCE, PowerShell `'` injection, self-overwrite, and "frankeninstall" deadlock (`release/templates/update.cmd:53-61, 77-124, 145, 184-216`):**
   - Unvalidated `$r.tag_name` (`%LATEST%`) from the GitHub API is expanded unquoted in `cmd.exe` (lines 100, 104, 107, 115, 184, 201, 232, 234) — a tag with `& <cmd>` or `"` executes arbitrary commands *before* the `[Y/N]` prompt. `%ASSET_URL%` is not restricted to `https://` (`file://`/`http://` or quote breakout into `curl` flags).
   - Lines 190 & 194 interpolate `%ZIP%`/`%UNPACK%` into single-quoted PowerShell literals (`-LiteralPath '%ZIP%'`), breaking updates for usernames with `'` (e.g. `O'Brien`) and allowing PowerShell injection via `TEMP`/`UPDATE_API_BASE`. `for /f` single-quoted commands (lines 54, 88-90, 124) also break on `'` in paths.
   - Line 200 mirrors `%UNPACK%` over `%DEST%`, overwriting `update.cmd` while `cmd.exe` executes it by byte offset; any length shift before line 201 makes `cmd.exe` resume mid-line in the new file.
   - If `robocopy /MIR` copies `VERSION` and then fails (`exit >= 8`), re-running `update.cmd` never checks `.install-complete` (line 100 sees `INSTALLED == LATEST` and exits `0` on a broken install). If `VERSION` was not copied yet, line 145 deletes `%BACKUP%` and snapshots the half-broken tree over it.
   - Uses fixed `%TEMP%` paths (`cs-update-app.zip`, `cs-update-app`) and never checks whether `rmdir /s /q "%UNPACK%"` succeeded.
3. **`ERRORLEVEL` clobbering masks failed mirrors (`install.cmd:88-98`, `update.cmd:200-216`):**
   - Both scripts run `echo ... >> "%DEST%\install-log.txt"` *before* `if errorlevel 8`. If both `robocopy` and the log write fail, `ERRORLEVEL` resets to `1`, stamping `.install-complete` over a broken install and deleting `%BACKUP%`.
4. **Parentheses/ampersands/trailing-backslash path bugs & `launch.cmd`/`start.bat`/`export.cmd` bugs:**
   - Unquoted `%DEST%`/`%BACKUP%` inside `if (...)` blocks (`install.cmd:59`, `update.cmd:49, 205, 224`) crash on `)` (e.g. `Program Files (x86)`) and run commands on `&`; trailing `\` on `CAMPAIGN_STUDIO_HOME` breaks `robocopy` quoting.
   - `launch.cmd:16-23` interpolates `%ROOT%` into single-quoted PowerShell (injection + silent permanent shortcut failure on `'` in username), echoes `%STUDIO_PORT%` unquoted, and omits `-X utf8`.
   - `export.cmd:11, 17` runs `cd /d "%ROOT%studio"` before `export_campaign.py %*`, sending relative `--out .\backup.zip` inside `%ROOT%studio\` (wiped on next update!) and breaking relative `--restore`, and omits `-X utf8`.
   - `studio/start.bat:9-15, 36-38` is vulnerable to `set /p REPLY` command injection, never verifies Python `>= 3.10`, and jumps to `:boot` when the user answers `N`.
   - `studio/tests/test_release_seams.py:194, 475` invoke `cmd /c export.cmd` and `cmd /c install.cmd` without `.\` or absolute paths, failing under `NoDefaultCurrentDirectoryInExePath` / stripped `PATH`.

## Proposal

1. `install.cmd`: fix `"%DEST%\campaigns"` and add `"%DEST%\campaign-data"` in `/XD`; strip any trailing `\` from `DEST`; capture `set "RC=%ERRORLEVEL%"` immediately after `robocopy` before logging; use delayed expansion (`!DEST!`) or avoid unquoted `%VAR%` in `if (...)` / `echo`.
2. `update.cmd`:
   - Self-relaunch from a unique `%TEMP%\cs-update-<pid>-<rand>\` copy (passing original `%DEST%`) so `robocopy /MIR` never overwrites the script `cmd.exe` is reading.
   - Validate `LATEST` strictly (`^v?[0-9]+\.[0-9]+\.[0-9]+([+-][A-Za-z0-9._-]+)?$`) and `ASSET_URL` strictly (`^https://github\.com/...` or matching `UPDATE_API_BASE` scheme/host) inside the PowerShell metadata script before emitting them; pass paths to PowerShell via environment variables (`$env:CS_ZIP`, `$env:CS_UNPACK`), never single-quoted interpolation.
   - Gate the "already up to date" fast path on BOTH `VERSION` matching AND `.install-complete` matching `VERSION` (matching `install.cmd`).
   - Preserve an existing `%BACKUP%` when a prior swap did not stamp `.install-complete` (never overwrite the clean backup with a broken tree).
   - Capture `set "RC=%ERRORLEVEL%"` immediately after `robocopy` before logging; verify `UNPACK` dir is cleanly empty before `Expand-Archive`; use unique temp staging dir; use delayed expansion for path echoes.
3. `launch.cmd` & `export.cmd`:
   - Pass `%ROOT%` via env vars to PowerShell in `launch.cmd`, only stamp `.shortcut-created` when shortcut creation exits 0, add `-X utf8`, and safely echo `STUDIO_PORT`.
   - In `export.cmd`, do NOT `cd /d "%ROOT%studio"` — invoke `"%ROOT%runtime\python\python.exe" -X utf8 "%ROOT%studio\export_campaign.py" %*` so relative user paths resolve against the user's current working directory.
4. `studio/start.bat`:
   - Use `choice /c YN /n` (or delayed expansion `!REPLY!`) instead of unquoted `set /p` in `if`, check Python `>= 3.10`, and exit cleanly on `N`.
5. `studio/tests/test_release_seams.py`: invoke `str(root / "export.cmd")` and `str(src / "install.cmd")` explicitly so tests pass under hardened `cmd.exe` environments.

## Acceptance criteria

- [x] `install.cmd` excludes `"%DEST%\campaigns"` and `"%DEST%\campaign-data"` and preserves legacy campaigns when `move` fails — pinned by `studio/tests/test_release_seams.py::test_install_cmd_preserves_legacy_campaigns_on_failed_move`
- [x] `install.cmd` and `update.cmd` preserve `robocopy` exit code even when `install-log.txt` cannot be written — pinned by `studio/tests/test_update_cmd.py::test_robocopy_errorlevel_captured_before_log`
- [x] `update.cmd` refuses malicious `tag_name` / non-`https://` `ASSET_URL`, works under a path containing `'` and `)` (e.g. `O'Brien (Test)`), runs from a temp copy without self-overwrite, and recovers after a partial failed swap without destroying `%BACKUP%` — pinned by `studio/tests/test_update_cmd.py::test_update_cmd_tag_validation_self_copy_and_partial_recovery`
- [x] `export.cmd` resolves relative `--out` and `--restore` against caller CWD (never `%ROOT%studio`) — pinned by `studio/tests/test_release_seams.py::test_export_cmd_preserves_caller_cwd`
- [x] `launch.cmd` succeeds on paths with `'` and runs `-X utf8`; `studio/start.bat` rejects shell metacharacters, checks Python `>= 3.10`, and exits on `N` — pinned by `studio/tests/test_release_seams.py::test_launch_and_start_bat_hardening`

## Implementation notes (2026-12-02)

- Fixed `install.cmd` `/XD` typo (`"%DEST%\campaigns"`) and added `"%DEST%\campaign-data"`, trailing-`\` normalization, quoted echo lines inside `if (...)`, and immediate `set "RC=%ERRORLEVEL%"` before log append.
- Hardened `update.cmd` to self-stage to `%TEMP%` and transfer control without `call` (preventing mid-execution self-overwrite), validate `tag_name` and `browser_download_url` inside PowerShell (using `$env:CS_*` env vars instead of single-quoted string interpolation and `\x22` hex escapes for `cmd.exe` safety), use unique per-run `%WORK%` dirs and `for /f "usebackq"` over temp files (surviving `'` and `)` in paths), gate the fast path on line-1 build-stamp parity with `.install-complete`, preserve an existing `.update-backup` on partial-swap retries, and capture `RC` before logging.
- Hardened `launch.cmd` (`$env:CS_ROOT`, conditional `.shortcut-created`, `-X utf8`), `export.cmd` (removed `cd /d "%ROOT%studio"` so relative paths resolve against caller CWD, added `-X utf8`), and `studio/start.bat` (`sys.version_info >= (3, 10)`, `choice /C YN`, clean exit on `N`).
- Updated `test_release_seams.py` to invoke explicit script paths (fixing `NoDefaultCurrentDirectoryInExePath` failures) and copy/junction `pyvenv.cfg` + `Lib` when running under a `.venv` interpreter.

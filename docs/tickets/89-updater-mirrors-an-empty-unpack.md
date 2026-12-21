# 89 — `update.cmd` mirrors an empty unpack over the install and says "Updated"

**Status:** in-progress (2026-12-20)
**Priority:** P1 — the friend-visible updater deletes the app tree it is updating, exits 0, and prints success
**Area:** `release/templates/update.cmd`, `studio/tests/test_update_cmd.py`, `.gitattributes`
**Found by:** CI's Windows legs, every push since `4cfcc99` (ticket 74, 2026-12-03); diagnosed 2026-12-20

## Problem

On GitHub's `windows-latest` runners (Windows Server 2025) both end-to-end
legs that reach the swap fail the same way, on 10 of 10 legs across py3.10
and 3.11 (`test_update_lands_the_new_app_and_never_touches_the_guarded`,
`test_update_cmd_tag_validation_self_copy_and_partial_recovery`):
`update.cmd` exits 0 and prints `Updated to v0.1.1`, and afterwards the
install's `VERSION` and `studio\server.py` no longer exist. The same two
tests pass on the maintainer's Windows 11 machine, which is why ticket
74's "31/31 passed" was true when it was written.

The mechanism, in three steps:

1. `Expand-Archive` (Windows PowerShell 5.1, `Microsoft.PowerShell.Archive`
   1.0.1.0) answers an entry it refuses — a device-path prefix or any `:`
   in the name, or a destination its containment check rejects — with
   `Write-Error` and `continue`. That error is non-terminating, and
   `powershell -Command` **exits 0** after it (measured 2026-12-20; only
   `$ErrorActionPreference='Stop'` makes it exit 1).
2. The refusal that depends on the environment is the containment check,
   `$currentArchiveEntryPath.StartsWith($expandedDir, [StringComparison]::Ordinal)`
   — an exact, case-sensitive comparison of the destination path as text.
   The runner's `TEMP` is the 8.3 short form
   `C:\Users\RUNNER~1\AppData\Local\Temp`, and `update.cmd` builds its work
   and unpack folders under `%TEMP%`. On this laptop the two path lookups
   agree on the short form, so it does not reproduce here; the runner's
   first green leg after the fix is the closing evidence.
3. `update.cmd` took that 0 as a complete unpack (`UNPACK_OK=1`) and ran
   `robocopy "%UNPACK%" "%DEST%" /MIR`, which mirrors an empty folder over
   the install and deletes everything the payload does not carry.

Nothing checked the unpack before the mirror, so the class is wider than
the runner. On the maintainer's machine, with no 8.3 name anywhere, a
payload with no `VERSION` produced the same wipe
(`test_payload_without_version_never_reaches_the_mirror`), and so did a
payload carrying one refused entry
(`test_a_refused_archive_entry_stops_the_update`).

Two smaller defects in the same steps, found while fixing:

- Both "retry five seconds later" pauses use `timeout /t 5 /nobreak`, and
  `timeout.exe` exits at once with an error when stdin is redirected —
  which it always is under the tests, and is for anyone scripting the
  updater. The unpack retry and the backup-removal retry both ran
  immediately.
- `.gitattributes` pins `*.bat` and `*.ps1` to CRLF but not `*.cmd`. A
  checkout without `core.autocrlf=true` gets LF-only
  `update.cmd`/`install.cmd`/`launch.cmd`, and `release/build_release.py`
  stages the templates from the working tree. Ticket 74 added seven
  `goto :label` jumps to `update.cmd`, and label lookup is what `cmd.exe`
  mis-parses in an LF-only batch file.

## Proposal

1. In `update.cmd`, both `Expand-Archive` invocations run under
   `$ErrorActionPreference='Stop'`, so every refused entry fails the
   attempt and only the bounded retry decides; and the archive and the
   destination are handed over in long form
   (`(Get-Item -LiteralPath ...).FullName`) inside the same call, so the
   text comparison never sees an 8.3 name.
2. A new step 7b, before the mirror: the unpack must carry a `VERSION`
   whose `app-release:` equals the release whose hash was just verified,
   and `studio\server.py`. Anything else is "not a complete payload":
   `Nothing was changed`, exit 1.
3. Both `timeout` waits become
   `powershell -NoProfile -Command "Start-Sleep -Seconds 5"` (PowerShell
   is already a stated dependency of the script; no new tool).
4. `.gitattributes`: `*.cmd text eol=crlf`.

## Acceptance criteria

- [x] An entry `Expand-Archive` refuses stops the update — exit 1, `Nothing was changed`, the install byte-identical — pinned by `studio/tests/test_update_cmd.py::test_a_refused_archive_entry_stops_the_update`
- [x] An unpack without `VERSION` never reaches the `/MIR` — pinned by `studio/tests/test_update_cmd.py::test_payload_without_version_never_reaches_the_mirror`
- [x] Both unpack calls stop on error and take long-form paths; the verification sits before the `robocopy ... /MIR`; no `timeout /t` remains — pinned by `studio/tests/test_update_cmd.py::test_an_unverified_or_empty_unpack_never_reaches_the_mirror`
- [x] The pre-existing end-to-end legs pass on Windows 11 with `TEMP` in both its long and its 8.3 short form (14/14, 2026-12-20)
- [ ] The two legs pass on GitHub's `windows-latest` runners, py3.10 and 3.11 — the first green Windows legs since 2026-12-03

## Implementation notes (2026-12-20)

- Landed as proposed. All three new pins were red against the unfixed
  `update.cmd` first (the two end-to-end ones reproduced the wipe on
  Windows 11: exit 0, `Updated to v0.1.1`), then green after the fix.
- One deliberate deviation from the first draft of step 7b: it also
  required `launch.cmd` in the unpack. That failed
  `test_update_cmd_tag_validation_self_copy_and_partial_recovery`, whose
  synthetic payload is deliberately minimal (VERSION, `studio/server.py`,
  `update.cmd`). `VERSION` carrying the verified release plus
  `studio\server.py` already separates a payload from an empty or partial
  unpack — and under `Stop` a partial extraction can no longer reach the
  check — so the requirement was dropped rather than rewriting an existing
  test's payload.
- Not fixed here, its own ticket if taken: `update.cmd` stages a copy of
  itself in `%TEMP%\cs-update-self-*` and never removes it — one folder
  left behind per run, on every machine.

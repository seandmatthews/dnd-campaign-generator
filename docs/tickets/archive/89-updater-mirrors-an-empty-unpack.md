# 89 — `update.cmd` mirrors an empty unpack over the install and says "Updated"

**Status:** completed (2026-12-21; first green Windows legs since 2026-12-03, CI run 50704093265)
**Priority:** P1 — the friend-visible updater deletes the app tree it is updating, exits 0, and prints success
**Area:** `release/templates/update.cmd`, `studio/tests/test_update_cmd.py`, `.gitattributes`
**Found by:** CI's Windows legs, every push since `4cfcc99` (ticket 74, 2026-12-03); diagnosed 2026-12-20/21

## Problem

On GitHub's `windows-latest` runners (Windows Server 2025) both end-to-end
legs that reach the swap failed the same way, on 10 of 10 legs across
py3.10 and 3.11 (`test_update_lands_the_new_app_and_never_touches_the_guarded`,
`test_update_cmd_tag_validation_self_copy_and_partial_recovery`):
`update.cmd` exited 0 and printed `Updated to v0.1.1`, and afterwards the
install's `VERSION` and `studio\server.py` no longer existed. The same two
tests pass on the maintainer's Windows 11 machine, which is why ticket
74's "31/31 passed" was true when it was written.

The mechanism, in three steps:

1. On the runner, `Expand-Archive` throws: `Cannot find an overload for
   "ExtractToDirectory" and the argument count: "3"`
   (`FullyQualifiedErrorId : MethodCountCouldNotFindBest`). Seen in the
   first CI run that failed loudly, [50702129083](https://github.com/seandmatthews/dnd-campaign-generator/actions/runs/50702129083)
   (2026-12-21). Which `Microsoft.PowerShell.Archive` the runner loads,
   and why that overload is missing there, was not established. The
   inbox module on the maintainer's machine extracts entry by entry and
   never calls `ExtractToDirectory`, and the same command works there.
2. A failed cmdlet does not fail `powershell -Command`. Without
   `$ErrorActionPreference='Stop'` the process exits 0 after a
   non-terminating error (measured 2026-12-20), and a statement that dies
   inside a function leaves an empty destination behind.
3. `update.cmd` took that 0 as a complete unpack (`UNPACK_OK=1`) and ran
   `robocopy "%UNPACK%" "%DEST%" /MIR`, which mirrors an empty folder over
   the install and deletes everything the payload does not carry.

Nothing checked the unpack before the mirror, so the class is wider than
the runner. On the maintainer's machine, with no runner in sight, the
original script wiped the install three ways — each pin was red against
it first: from an archive with no entries (exit 0, `Updated to v0.1.1`,
2.8 s), from a payload with no `VERSION`, and from a payload carrying one
entry with a `:` in its name.

A first theory — that the runner's 8.3 short `TEMP`
(`C:\Users\RUNNER~1\...`) made the extractor's containment check refuse
every entry — was wrong; the first loud run showed the real error. The
short-name form is still exercised: the pins pass with `TEMP` in that
form.

Two smaller defects in the same steps, found while fixing:

- Both "retry five seconds later" pauses used `timeout /t 5 /nobreak`, and
  `timeout.exe` exits at once with an error when stdin is redirected —
  which it always is under the tests, and is for anyone scripting the
  updater. The unpack retry and the backup-removal retry both ran
  immediately.
- `.gitattributes` pinned `*.bat` and `*.ps1` to CRLF but not `*.cmd`. A
  checkout without `core.autocrlf=true` gets LF-only
  `update.cmd`/`install.cmd`/`launch.cmd`, and `release/build_release.py`
  stages the templates from the working tree. Ticket 74 added seven
  `goto :label` jumps to `update.cmd`, and label lookup is what `cmd.exe`
  mis-parses in an LF-only batch file.

## Proposal

1. `update.cmd` stops using `Expand-Archive`. A subroutine at the end of
   the file (`:unpack_payload`, called once plus the one bounded retry)
   extracts the payload with .NET directly under
   `$ErrorActionPreference='Stop'`. It refuses an archive with no
   entries; an entry name holding a `:`; the `\\.\` and `\\?\`
   device-path prefixes; reserved device-name segments (`CON`, `NUL`,
   `COM1`, …); and any target that would land outside the unpack folder.
   Every refusal is a throw, so `powershell` exits 1 and `UNPACK_OK`
   stays unset. A failed cmdlet can no longer look like success on any
   machine, runner or not.
2. A new step 7b, before the mirror: the unpack must carry a `VERSION`
   whose `app-release:` equals the release whose hash was just verified,
   and `studio\server.py`. Anything else is "not a complete payload":
   `Nothing was changed`, exit 1.
3. Both `timeout` waits become
   `powershell -NoProfile -Command "Start-Sleep -Seconds 5"` (PowerShell
   is already a stated dependency of the script; no new tool).
4. `.gitattributes`: `*.cmd text eol=crlf`.

## Acceptance criteria

- [x] An archive with no entries never reaches the `/MIR` — pinned by `studio/tests/test_update_cmd.py::test_an_empty_archive_never_reaches_the_mirror` (red against the original script: exit 0, `Updated to v0.1.1`)
- [x] An entry the extractor must refuse stops the update — a device-name suffix, a hop outside the unpack folder, a reserved device name; each exit 1, `Nothing was changed`, the install byte-identical — pinned by `studio/tests/test_update_cmd.py::test_a_refused_archive_entry_stops_the_update`
- [x] An unpack without `VERSION` never reaches the `/MIR` — pinned by `studio/tests/test_update_cmd.py::test_payload_without_version_never_reaches_the_mirror`
- [x] The unpack is not `Expand-Archive`, runs under `Stop`, carries every refusal rule, is verified before the `robocopy ... /MIR`, and is retried exactly once; no `timeout /t` remains — pinned by `studio/tests/test_update_cmd.py::test_an_unverified_or_empty_unpack_never_reaches_the_mirror`
- [x] The pre-existing end-to-end legs pass on Windows 11 with `TEMP` in both its long and its 8.3 short form (15/15, 2026-12-21)
- [x] The two legs pass on GitHub's `windows-latest` runners, py3.10 and 3.11 — the first green Windows legs since 2026-12-03 ([50704093265](https://github.com/seandmatthews/dnd-campaign-generator/actions/runs/50704093265), 2026-12-21: `studio` 834 passed / 0 failed on both, e2e 4/4 on both)

## Implementation notes (2026-12-21)

- **First attempt, superseded:** kept `Expand-Archive`, added
  `$ErrorActionPreference='Stop'` and long-form paths on the theory that
  the short `TEMP` broke its containment check, plus step 7b. CI run
  50702129083: both Ubuntu legs green; both Windows legs failed loudly —
  "Could not unpack the payload. Nothing was changed.", exit 1, no wipe —
  with the `ExtractToDirectory` overload error in the output. So the
  safety half held and the theory was wrong; the extraction was then
  rewritten as proposed.
- **Test changes that are not mechanical:**
  `test_the_explicitness_contract` pinned `Expand-Archive` twice — its
  presence, and exactly two `-LiteralPath` calls as the "one bounded
  retry" pin. Both now pin `call :unpack_payload` (exactly two), because
  the mechanism they named is gone.
- Step 7b's first draft also required `launch.cmd` in the unpack. That
  failed `test_update_cmd_tag_validation_self_copy_and_partial_recovery`,
  whose synthetic payload is deliberately minimal (VERSION,
  `studio/server.py`, `update.cmd`). `VERSION` carrying the verified
  release plus `studio\server.py` already separates a payload from an
  empty or partial unpack, so the requirement was dropped rather than
  rewriting an existing test's payload.
- Not fixed here, its own ticket if taken: `update.cmd` stages a copy of
  itself in `%TEMP%\cs-update-self-*` and never removes it — one folder
  left behind per run, on every machine (82 from one day of running the
  suite here).

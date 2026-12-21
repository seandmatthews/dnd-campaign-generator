# 98 — both updaters that ever shipped get hijacked when the mirror replaces `update.cmd` under cmd.exe

**Status:** proposed
**Priority:** P1 — on the v0.1.1 → next-release hop the shipped updater swaps the app tree and then reports "Nothing was changed", exits 1, and skips its own completion steps
**Area:** `release/templates/update.cmd`, `studio/tests/test_update_cmd.py`, two new fixtures (the shipped updater scripts), `release/README.md`
**Found by:** the v0.1.2 hop rehearsal, 2026-12-20 — the real shipped updaters run unmodified against the real v0.1.2 payload. The v0.1.2 release is held on this ticket.

## Problem

cmd.exe executes a batch file by byte offset and re-reads the file after
every line. Step 7 of `update.cmd` mirrors the app payload over the
install with `robocopy /MIR`; the payload carries a new `update.cmd`; so
the running script is replaced on disk mid-run, and cmd keeps executing
the NEW file from the OLD script's offset. The updater on `main` since
ticket 74 avoids this by running from a self-copy in `%TEMP%` — but that
fix can only reach a machine through an update, and the update is exactly
what the old scripts perform.

Two updater scripts ever shipped, and neither has the self-copy:

| script | shipped in | bytes (CRLF) | mirror line at | resumes at |
|---|---|---|---|---|
| `0a4174b` (initial) | the only updater-bearing full exe, `CampaignStudio-0.1.1+20261026195901+…exe`, 2026-10-26 | 8,878 | 7,796 | **8,024** |
| `387d110` (review round) | the v0.1.1 GitHub app payload (tagged at `f455724`, before `ca53077`) | 9,063 | 7,981 | **8,209** |

Both carry the same 854-byte tail after the mirror: log the robocopy
exit code, refuse on 8 or more, re-stamp `.install-complete`, remove the
backup, delete the `%TEMP%` files, log completion, print `Updated to`,
`exit /b 0`.

Against the template as of 79aad98 (16,528 bytes) neither offset is the
start of a line: 8,024 is the LF of `  goto :fail`, so the next thing cmd
reads is a bare `)`; 8,209 lands mid-word in
`rem       prior swap failed before stamping .install-complete…`, so the
first command executed is `r swap failed before stamping …`.

**Rehearsal, 2026-12-20.** A faithful install: the real v0.1.1 payload
extracted (its `update.cmd` swapped for the `0a4174b` bytes in the
second run), sentinels for the key, a campaign, both once-shipped packs
and the installer log, plus a stray app file and a friend-edited one.
Each shipped script was then run exactly as a friend double-clicks it,
the only deviation being `UPDATE_API_BASE` pointed at a local stand-in
for GitHub's `releases/latest` serving the real v0.1.2 payload. Same
result both times:

- the swap itself is correct: all 159 payload files present
  byte-for-byte, the stray file deleted, the edited file restored, every
  sentinel intact, `VERSION` reads `app-release: v0.1.2`;
- then the old script's execution runs the NEW script's step 6 with the
  OLD environment. It prints `Keeping existing backup from the
  interrupted swap`, then `Swapping in v0.1.2 …`, then
  `The download did not unpack into a complete payload for v0.1.2.` /
  `Nothing was changed - this is worth reporting.`, and exits 1 after
  about 5.5 s. Stderr carries `'r' is not recognized as an internal or
  external command` (the `387d110` run), `Access is denied.`, and
  `The system cannot find the file \payload.txt.`;
- the old script's tail never runs. Afterwards, in both runs:
  `.install-complete` is missing (the mirror deleted it and nothing
  re-stamped it), `.update-backup` is still in the install (173 files),
  `%TEMP%` still holds `cs-update-app\`, `cs-update-app.zip` and
  `cs-update-meta.txt`, and the install log has no completion line. The
  friend is told nothing changed when everything did.

Why nobody saw it before: the v0.1.0 → v0.1.1 hop passed live three
times in October, when the incoming `update.cmd` was close in length to
the running one and the hijack landed on harmless bytes. Ticket 74's
pins run the new script only against itself.

**Exposure.** Whoever installed from the 2026-10-26 exe. Installs from
the 2026-10-05 exe (the Desktop handout) have no updater at all and
update only through a new full exe.

## Proposal

1. **Guard lines at the two offsets.** In the template's pre-mirror
   flow, each offset begins
   `if not defined CS_UPDATER_012 goto :bridge_old_updater`. The
   variable is set on the script's second line, so the new flow never
   takes the jump, and no shipped script defines it. `rem` lines pad the
   file so both offsets are exact; today both fall inside step 6.
2. **The bridge tail.** After the subroutines, `:bridge_old_updater`
   carries the shipped scripts' own tail verbatim — it runs with their
   variables (`DEST`, `BACKUP`, `ZIP`, `UNPACK`, `META`, `LATEST`) and
   with `%ERRORLEVEL%` still holding the mirror's robocopy exit code —
   and ends `exit /b 0`.
3. **Pins, in `studio/tests/test_update_cmd.py`:**
   - structural: the bytes at 8,024 and 8,209 each start the guard line,
     both offsets computed from the fixture scripts' own mirror line;
   - end-to-end: the two shipped scripts as fixtures
     (`studio/tests/fixtures/update-0a4174b.cmd`,
     `update-387d110.cmd`; bytes from git, CRLF), each run as the
     updater of a scratch install against the existing `release_server`
     fixture, serving a payload whose `update.cmd` is the current
     template.
4. `release/README.md`: one paragraph — the bridge exists for one hop;
   an edit above the guards must re-pad (the structural pin names the
   offset); it can go once no install older than the first self-copying
   updater can still run an update.
5. Order: lands after ticket 93 — same file, and its edits move the
   offsets.

## Acceptance criteria

- [ ] For each shipped script, an unmodified run against a scratch
      install that mirrors the current template ends with exit 0,
      `Updated to <tag>`, `.install-complete` byte-equal to the new
      `VERSION`, no `.update-backup`, nothing left in `%TEMP%` — pinned
      by two end-to-end tests in `studio/tests/test_update_cmd.py`
- [ ] The guard line starts at byte 8,024 and at byte 8,209 of
      `release/templates/update.cmd` — pinned by a structural test
- [ ] The new updater's own end-to-end legs are unchanged and green
      (`test_update_lands_the_new_app_and_never_touches_the_guarded`,
      `test_update_cmd_tag_validation_self_copy_and_partial_recovery`)
- [ ] Both scripts rehearsed again against a freshly built payload, the
      output pasted into Implementation notes

## Open decision (user)

Whether v0.1.2 ships before this lands. Publishing to `latest` is what
makes an old updater run. With the bridge the hop is clean; without it,
a 2026-10-26-exe user ends on a working v0.1.2 after being told
"Nothing was changed", with a stale-looking install behind them. The
release stays untagged until that is decided.

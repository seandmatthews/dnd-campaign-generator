# 98 — both updaters that ever shipped get hijacked when the mirror replaces `update.cmd` under cmd.exe

**Status:** completed (2026-12-23)
**Priority:** P1 — on the v0.1.1 → next-release hop the shipped updater swaps the app tree and then reports "Nothing was changed", exits 1, and skips its own completion steps
**Area:** `release/templates/update.cmd`, `studio/tests/test_update_cmd.py`, `studio/tests/fixtures/update-{0a4174b,387d110}.cmd` (new), `.gitattributes`, `release/README.md`
**Found by:** the v0.1.2 hop rehearsal, 2026-12-20 — the real shipped updaters run unmodified against a real v0.1.2 payload. The v0.1.2 release was held on this ticket.

## Problem

cmd.exe executes a batch file by byte offset and re-reads the file after
every line. Step 7 of `update.cmd` mirrors the app payload over the
install with `robocopy /MIR`; the payload carries a new `update.cmd`; so
the running script is replaced on disk mid-run, and cmd keeps executing
the NEW file from the OLD script's offset. The updater on `main` since
ticket 74 avoids this by running from a self-copy in `%TEMP%` — but that
fix can only reach a machine through an update, and the update is exactly
what the old scripts perform.

Two updater scripts ever shipped, and neither has the self-copy. Where
cmd.exe resumes inside the new file is a property of the bytes a friend
actually has, so line endings count:

| script | shipped in | bytes as shipped | line endings | resumes at |
|---|---|---|---|---|
| `0a4174b` (initial) | the only updater-bearing full exe, `CampaignStudio-0.1.1+20261026195901+…exe`, 2026-10-26 | 8,671 | **LF** | **7,838** |
| `387d110` (review round) | the v0.1.1 GitHub app payload, `CampaignStudio-app-0.1.1+20261027140833+…zip` (tagged at `f455724`, before `ca53077`) | 9,063 | CRLF | **8,209** |

Both carry the same tail after the mirror: log the robocopy exit code,
refuse on 8 or more, re-stamp `.install-complete`, remove the backup,
delete the `%TEMP%` files, log completion, print `Updated to`,
`exit /b 0`.

**Correction, 2026-12-23.** This ticket first pinned `0a4174b` at 8,024
bytes-from-the-top — its script read with CRLF line endings, which is how
a checkout of `0a4174b` looks today. The exe does not carry that file: its
7z payload holds 8,671 bytes with not one CR, so on every install made
from that exe cmd.exe resumes at 7,838. The offset was confirmed live
against a template guarded at 8,024 only: the exe's script executed
`'-----------------------------' is not recognized` (the 29 dashes at byte
7,838), fell through the `rem` padding into the 8,024 guard with
`ERRORLEVEL 9009`, and the bridge refused a swap that had succeeded —
`The swap did not finish cleanly (robocopy exit 9009)`, exit 1, no
completion stamp, backup and `%TEMP%` files kept. A bridge built on the
first table would have missed every install from the 2026-10-26 exe.

**Rehearsal, 2026-12-20.** A faithful install: a real v0.1.1 payload
extracted, sentinels for the key, a campaign, both once-shipped packs
and the installer log, plus a stray app file and a friend-edited one.
Each shipped script was then run exactly as a friend double-clicks it,
the only deviation being `UPDATE_API_BASE` pointed at a local stand-in
for GitHub's `releases/latest` serving a v0.1.2 payload built from a
template without the bridge:

- the swap itself is correct: every payload file present byte-for-byte,
  the stray file deleted, the edited file restored, every sentinel
  intact, `VERSION` reads `app-release: v0.1.2`;
- then the old script's execution runs the NEW script's step 6 with the
  OLD environment. It prints `Keeping existing backup from the
  interrupted swap`, then `Swapping in v0.1.2 …`, then `The download did
  not unpack into a complete payload for v0.1.2.` / `Nothing was changed
  - this is worth reporting.`, and exits 1. Stderr carries `'r' is not
  recognized as an internal or external command` (byte 8,209 lands
  mid-word in a `rem` line of that template);
- the old script's tail never runs: `.install-complete` is missing (the
  mirror deleted it and nothing re-stamped it), `.update-backup` is still
  in the install, `%TEMP%` still holds `cs-update-app\`,
  `cs-update-app.zip` and `cs-update-meta.txt`, and the install log has
  no completion line. The friend is told nothing changed when everything
  did.

Why nobody saw it before: the v0.1.0 → v0.1.1 hop passed live three
times in October, when the incoming `update.cmd` was close in length to
the running one and the hijack landed on harmless bytes. Ticket 74's
pins run the new script only against itself.

**Exposure.** Whoever installed from the 2026-10-26 exe (`0a4174b`), and
whoever's install received its `update.cmd` from the v0.1.1 GitHub
payload (`387d110`). Installs from the 2026-10-05 exe (the Desktop
handout) have no updater at all and update only through a new full exe.

## Proposal

1. **Guard lines at the offsets.** In the template's pre-mirror flow,
   each offset begins
   `if not defined CS_UPDATER_012 goto :bridge_old_updater`. The variable
   is set before anything else in the new script, so the new flow never
   takes the jump, and no shipped script defines it. `rem` lines pad the
   file so each offset is exact.
2. **The bridge tail.** After the subroutines, `:bridge_old_updater`
   finishes the swap with the shipped scripts' own variables (`DEST`,
   `BACKUP`, `ZIP`, `UNPACK`, `META`, `LATEST`) and with `%ERRORLEVEL%`
   still holding the mirror's robocopy exit code, and ends `exit /b 0`.
3. **Pins, in `studio/tests/test_update_cmd.py`:** a structural pin on
   the bytes at each offset, and an end-to-end leg per shipped script
   (the script as a fixture, run as the updater of a scratch install
   against the `release_server` fixture serving a payload whose
   `update.cmd` is the current template).
4. `release/README.md`: the bridge exists for one hop; an edit above the
   guards must re-pad; it can go once no install older than the first
   self-copying updater can still run an update.
5. Order: lands after ticket 93 — same file, and its edits move the
   offsets.

## Acceptance criteria

- [x] For each shipped script, an unmodified run against a scratch
      install that mirrors the current template ends with exit 0,
      `Updated to <tag>`, `.install-complete` byte-equal to the new
      `VERSION`, no `.update-backup`, nothing left in `%TEMP%` — pinned by
      `studio/tests/test_update_cmd.py::test_shipped_v011_updater_bridges_cleanly_into_current_template[0a4174b]`
      and `[…-387d110]`
- [x] A guard line starts at byte 8,209 and at byte 8,024 of
      `release/templates/update.cmd` — **and at byte 7,838, where the
      script the exe actually shipped resumes (see the correction)** —
      pinned by
      `studio/tests/test_update_cmd.py::test_ticket_98_guard_lines_land_at_exact_shipped_resume_offsets`
- [x] The new updater's own end-to-end legs are unchanged and green
      (`test_update_lands_the_new_app_and_never_touches_the_guarded`,
      `test_update_cmd_tag_validation_self_copy_and_partial_recovery`)
- [x] Both scripts rehearsed again against a freshly built payload, the
      output pasted into Implementation notes

## Open decision (user)

Whether v0.1.2 ships before this lands. Publishing to `latest` is what
makes an old updater run. With the bridge the hop is clean; without it,
a 2026-10-26-exe user ends on a working v0.1.2 after being told
"Nothing was changed", with a stale-looking install behind them.

**Resolved 2026-12-23:** the bridge landed before any tag. v0.1.2 stays
untagged until the user pushes it.

## Implementation notes (2026-12-23)

Landed on `main` with the ride-along fixes of ticket 100 (same three
files; the padding depends on the exact bytes above the guards).

**Deviations from the proposal**

- **Three guards, at 7,838 / 8,024 / 8,209, not two.** The fixtures are
  the bytes that shipped, read out of the artifacts themselves:
  `update-0a4174b.cmd` from the 7z payload of
  `CampaignStudio-0.1.1+20261026195901+…exe` (`7zr x <exe> update.cmd`),
  `update-387d110.cmd` from the GitHub asset
  `CampaignStudio-app-0.1.1+20261027140833+…zip`. The first is LF, so the
  offset the ticket named for it was wrong (Problem, correction above).
  The 8,024 guard stays for the CRLF form of the same script: not known
  to have shipped, but it is the form this ticket first assumed and a
  guard costs one line. An LF `387d110` would resume at 8,018 — six bytes
  before the 8,024 guard, so no guard can sit there; it never shipped.
- **The fixtures are `-text` in `.gitattributes`.** `*.cmd text eol=crlf`
  would have rewritten the LF fixture to CRLF on every checkout: green
  on the machine that made it, and a test of the wrong bytes everywhere
  else. The structural pin now hashes each fixture.
- **The bridge tail is not the shipped tail verbatim.** Verbatim, it
  re-introduces the ticket 74 bug: both shipped tails log to
  `install-log.txt` before testing `errorlevel`, and `echo` resets
  `ERRORLEVEL` to 0, so a failed mirror would read as clean. The bridge
  captures `set "RC=%ERRORLEVEL%"` first, tests `if %RC% GEQ 8`, quotes
  `"%BACKUP%"`, checks the `.install-complete` copy, and reuses
  `:clear_backup` instead of a bare `rmdir`. Pinned by the RC-before-log
  clause of the structural test and by the end-to-end legs asserting the
  logged `robocopy exit` is below 8.
- The padding region carries the explanation: a `rem` block under the
  last guard, so its length does not compete with the offsets. The
  pre-mirror flow ends at byte 7,319; 519 bytes of headroom remain
  before the first guard.
- **A regression caught before it shipped:** the first working tree put
  the new `pause` after `call :drop_self_copy` at each staged-copy exit.
  Ticket 93's deleter fires one ping beat later, so on a double-click it
  deleted the running script under the "Press any key" prompt: seen live,
  exit code 1 and `The system cannot find the path specified.` after a
  good update. No other leg could see it — every run sets
  `STUDIO_NO_BROWSER`. The pause now precedes the call, pinned by
  `test_interactive_pause_gated_on_studio_no_browser` (order) and
  `test_an_interactive_update_pauses_before_the_self_copy_is_dropped`
  (a real interactive run).

**CI follow-up (2026-12-23).** The first push (`8e51768`) was red on both
Windows legs. The end-to-end legs run the shipped scripts, which still
unpack with `Expand-Archive`, and that throws on the runner. Cause, which
ticket 89 had left open: Actions steps run under PowerShell 7, whose
`PSModulePath` is inherited through python and cmd by Windows PowerShell
5.1; 5.1 then loads pwsh's `Microsoft.PowerShell.Archive`, which calls an
`ExtractToDirectory` overload .NET Framework lacks. Reproduced locally
under the runner's pwsh 7.6.11: the same two legs failed. They now drop
`PSModulePath`, as a double-click would; no template changed.

The bridge cannot help a v0.1.1 user who starts `update.cmd` from a
PowerShell 7 terminal: the shipped script mirrors the empty unpack and
the app files are deleted (seen in that reproduction). `llm.env`,
`campaign-data`, `runtime` and `.update-backup` survive; the full exe
repairs it. Double-clicking is safe - `release/README.md` says so.

**Rehearsal against a freshly built payload (2026-12-23).** Payload:
`python release/build_release.py --app-payload-only` with
`GITHUB_REF_NAME=v0.1.2`, the CI release job's exact build —
`CampaignStudio-app-0.1.2+20261223201000+v0.2.0+atlas-0.7.1.zip`, 159
files, 2,661,326 bytes, sha256
`586e6ec19813f2749fc48e4a02b1de54b3aeccda8f588592b04047e44697ae6f`. Its
`update.cmd` is byte-equal to the template, pure CRLF, guards at 7,838,
8,024 and 8,209.

Install: the real GitHub v0.1.1 asset extracted (`.install-complete`
copied from its `VERSION` as install.cmd does), plus `llm.env`, a
campaign, `runtime\` and `dnd-mapping\tools\` sentinels, an install log,
a stray app file and a friend-edited `studio/static/js/core.js`. The
`0a4174b` leg then had `update.cmd` replaced with the exe's bytes (8,671,
LF); the `387d110` leg kept the payload's own (9,063, CRLF; byte-equal to
the fixture). Stand-in `releases/latest` writing the body exactly as
`release.yml` does (`asset:` and `sha256:` lines, CRLF). Each run from the
install root with one `Y`, no `STUDIO_NO_BROWSER`:

```
=== 387d110: the shipped script, unmodified, run from the install root ===
  running update.cmd: 9063 bytes, CRLF=212
  (exit 0 after 4.2s)
    Campaign Studio updater
      build   : 0.1.1+20261027140833+v0.2.0+atlas-0.7.1
      release : v0.1.1
    Checking for a newer release ...
      latest : v0.1.2
  Update to v0.1.2 now? [Y/N] Y
    Downloading v0.1.2 ...
    Hash verified.
    Snapshotting the current app files ...
    Swapping in v0.1.2 ...

    Updated to v0.1.2. Start Campaign Studio from the desktop
    shortcut - your campaigns and key were never touched.

    Press any key to close.
    [ok] exit code 0
    [ok] stderr is curl's progress meter only: []
    [ok] all 159 payload files present byte-for-byte
    [ok] update.cmd is the current template
    [ok] .install-complete byte-equal to the new VERSION
    [ok] no .update-backup / no cs-update-app.zip / cs-update-app / cs-update-meta.txt
    [ok] stray app file deleted / friend-edited app file restored
    [ok] key, campaign, runtime and tools sentinels intact
    [ok] robocopy's own exit code logged: update robocopy exit 3 (target v0.1.2)
    [ok] completion line logged

=== 0a4174b: the shipped script, unmodified, run from the install root ===
  running update.cmd: 8671 bytes, CRLF=0
  (exit 0 after 4.1s)
  ... identical output and identical checks, all ok
```

22 checks per leg, all green. `studio/tests/test_update_cmd.py` and
`test_release_seams.py`: 48 passed on Windows. `ruff 0.16.9` (the lock's
pin) clean on CI's targets.

**Not done here.** After the hop the bridge can go, and with it the
reason `update.cmd` is 494 lines of batch: moving the update logic into a
small stdlib-only Python script run by `runtime\python\python.exe` would
retire this whole class of byte-offset and parsing bugs. Worth a ticket
once v0.1.2 is out and no v0.1.1 updater can still run.

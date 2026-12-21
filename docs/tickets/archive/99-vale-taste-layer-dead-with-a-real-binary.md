# 99 — the taste layer was dead with a real Vale: a rejected style key, and a cp1252 page that panicked the binary

**Status:** completed (2026-12-20)
**Priority:** P2 — with a genuine `vale` installed the layer reported one error and checked nothing: loud, but useless. Every test faked the binary's output.
**Area:** `verification/styles/Tabletop/EmDash.yml`, `verification/styles/Tabletop/Semicolons.yml`, `verification/check.py`, `verification/tests/test_check.py`, `verification/README.md`
**Found by:** running the real binary (vale 3.32.0, Windows) against the shipped styles, 2026-12-20 — closing the gap ticket 88's own notes left ("never validated against a real `vale` run")

## Problem

1. **Real Vale refuses the shipped styles.** `vale --config
   verification/.vale.ini --output=JSON <file>` exits 2 with
   `{"Code": "E201", "Path": ".../styles/Tabletop/EmDash.yml", "Text":
   "has invalid keys: 'count'"}` and prints no JSON. `count:` is not a key
   of Vale's `occurrence` extension (`max` / `min` are), and both
   occurrence styles carried it (`EmDash.yml:6`, `Semicolons.yml:6` at
   79aad98). So with a real vale on PATH, `vale_findings` always took its
   JSON-decode-failure branch and returned a single `vale/error`. The
   taste layer has never run for real; ticket 88's parser fix was correct
   but unreachable.
2. **A page that is not valid UTF-8 panics the real binary.**
   `vale ... resaved.md clean.md` → `panic: runtime error: index out of
   range [50] with length 50` (`lint.maskAt`), exit 2, empty output — one
   `vale/error` for the whole batch, the good pages unchecked. The ladder
   already files `prose/encoding` for such a page and keeps it out of the
   LLM passes, but handed it to Vale with the rest
   (`check.py`, the `vale_findings(files)` call site).
3. **Why nothing saw it.** Every Vale test substitutes `shutil.which` and
   `subprocess.run`; CI has no vale. The style YAML was only ever read by
   the tests' own string asserts.

## Proposal

1. Drop `count: max` from the two occurrence styles — `max:` alone is
   Vale's cap.
2. `vale_findings` leaves out paths that do not decode as UTF-8 (they
   already carry `prose/encoding`). A path that cannot be opened is passed
   through unchanged: that is Vale's own error to report, loudly.
3. Pins: a structural assert that no occurrence style carries `count:`;
   a fake-run assert that a cp1252 page is not on Vale's command line;
   and, whenever a real `vale` is on PATH, a live leg that runs the
   shipped styles end to end (it skips with a note otherwise). The README
   says so.

## Acceptance criteria

- [x] Real Vale loads the shipped styles and returns alerts — verified
      live with vale 3.32.0: 10 alerts on a sample tripping every rule,
      each carrying `Action, Check, Description, Line, Link, Match,
      Message, Severity, Span, Suggestions`; kept true by the live leg
      `real vale: the shipped styles load (no vale/error)` in
      `verification/tests/test_check.py`
- [x] A banned phrase comes back as a `vale/Tabletop.Regression` error on
      its line and a cap fires, through `check.vale_findings` — pinned by
      the two live legs beside it (same file)
- [x] No occurrence style carries `count:` — pinned by
      `no occurrence style carries the key real vale rejects`
- [x] A cp1252-resaved page is not on Vale's command line and no longer
      blanks the batch — pinned by
      `a page that is not UTF-8 is left out of the vale run` (fake binary,
      always runs) and
      `real vale: a cp1252 page beside a good one no longer blanks the
      batch` (live)
- [x] `python verification/tests/test_check.py` passes with no vale on
      PATH (CI's shape) and with the real binary on PATH — 2026-12-20,
      both green

## Implementation notes (2026-12-20)

- Landed as proposed, in this commit. No `proposed` phase: the fix is two
  style lines and one filter (the obvious-fix ruling) — but the two
  defects are recorded here because a mocked suite could not have found
  them, and the next reader of the Vale tests should know why a live leg
  exists.
- The live leg's own sample is two short lines and yields 2 alerts (the
  Regression error and the Semicolons suggestion).
- Considered, not done: Vale stays an optional install
  (`winget install Vale.Vale`) and absent from CI, so the live leg runs
  only on a machine that has it. The structural and fake-run pins are
  what CI holds.

# 95 — `configure_stdio()` on remaining engine CLIs and `specificity.md` schema alignment

**Status:** completed (2026-12-23)
**Priority:** P2 — remaining simulator CLIs lacked UTF-8 stdio reconfiguration on Windows cp1252 consoles, and `specificity.md` instructed a key not accepted by `check.py`
**Area:** `agentic-simulator/src/effects.py`, `agentic-simulator/src/goals.py`, `agentic-simulator/src/projects.py`, `agentic-simulator/tests/test_stdio_encoding.py`, `verification/prompts/specificity.md`, `verification/tests/test_check.py`
**Found by:** unpinned-fix audit, 2026-12-20

## Problem

1. `effects.py`, `goals.py`, and `projects.py` did not call `store.configure_stdio()` in `main()`, unlike the other simulator CLIs (`tick.py`, `views.py`, `ingest.py`, `why.py`), risking `UnicodeEncodeError` when printing em-dashes or non-ASCII YAML on Windows cp1252 consoles.
2. `verification/prompts/specificity.md` instructed models to emit a `rewrite` key that `_decorate()` in `verification/check.py` folded away instead of matching the strict schema keys (`rule`, `quote`, `note`, `severity`).

## Proposal

1. Call `configure_stdio()` at the start of `main()` in `effects.py`, `goals.py`, and `projects.py`, and pin every `agentic-simulator/src/` CLI module with a subprocess encoding test in `agentic-simulator/tests/test_stdio_encoding.py`.
2. Align `verification/prompts/specificity.md`'s example JSON with the first-class keys `_decorate()` expects, and pin all three non-discriminator prompts in `verification/tests/test_check.py`.

## Acceptance criteria

- [x] Every CLI module in `agentic-simulator/src/` calls `configure_stdio()` and handles UTF-8 output under a cp1252 console — pinned by `agentic-simulator/tests/test_stdio_encoding.py`
- [x] `verification/prompts/specificity.md` and sibling prompts match `_decorate()` / `findings.schema.json` — pinned by `verification/tests/test_check.py`

## Implementation notes (2026-12-23)

Finished from the 2026-12-21 WIP lane (`7689806`), verified `test_stdio_encoding.py`, `verification/tests/test_check.py`, and `ruff`. Note: `verification/check.py` itself still needs `configure_stdio()` (filed separately).

# 115 — simulator CLIs traceback on malformed or non-UTF-8 input instead of refusing

**Status:** proposed
**Priority:** P2 — raw tracebacks on hand-edited input, where the house answer is a one-line refusal naming the shape
**Area:** `agentic-simulator/src/` — `tick.py`, `views.py`, `effects.py`, `projects.py`, `why.py`, `ingest.py`, `store.py`, `rumors.py`; their suites under `agentic-simulator/tests/`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

Six findings, each reproduced at `def5101` against a scratch engine home.

**A. Non-UTF-8 state.** `UnicodeDecodeError` is a `ValueError`; these
loaders catch `(OSError, yaml.YAMLError)`: `tick.py:692-699`, `:715-721`,
`views.py:212`, `effects.py:598`, `projects.py:1009`, `:1070`, `why.py:162`,
`ingest.py:240`. A cp1252-saved `state.yaml` → rc 1,
`UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe9 in position 44`,
from each — tick's inspect, `--live` and `--why` included. Precedent:
`ingest.py:224`, `goals.py:199`, `tick.py:474` already add `ValueError`.

**B. Non-text place id.** `validate_state` (`store.py:354-357`) tests
`pid in seen_ids` with no type check — factions have one (`:413-420`):
`places: [{name: Testburg, id: [1]}]` → `TypeError: unhashable type:
'list'`, raw from `tick.py --live` (`tick.py:213` catches only
`ValueError`); `id: 1.5` passes silently.

**C. Digit lookalikes.** `effects.coerce_week` (`effects.py:130-131`),
`_validate_project_effect` (`:152-153`) and `why.why_cli`
(`why.py:139-142`) gate `int()` behind `.isdigit()` /
`.lstrip("-").isdigit()`: `"²"` is a digit to `isdigit()` and not to
`int()`, and `"--5"` passes the `lstrip` test → `ValueError` from
`coerce_week("²")`, from `after: "--5"` (`effects.py --check`, rc 1
traceback), and from `why.py ² mint` / `tick.py --why ² mint`.

**D. The projects CLI skips the shape gate.** `projects.py` never calls
`read_shape_errors`. `meta:` (null) → `AttributeError: 'NoneType' object
has no attribute 'get'` at `:970` (`report`) and `:793` (`apply_operations`);
`meta.applied_effects:` (null) with a completing project → `'NoneType`
object has no attribute 'append'` at `effects.py:314-315` (`--preview`).
`views.py` refuses the same file readably.

**E. `rumors: null`.** `rumors.heard` (`rumors.py:131`) iterates
`state.get("rumors", [])` → `TypeError: 'NoneType' object is not
iterable` from `views.py` and `tick.py` inspect; `read_shape_errors`
returns `[]`; only `--live` is gated (`store.py:514-517`).

**F. Lock after read.** `ingest.main`'s extract branch loads the state
at `:239` and takes `standalone_home_lock()` at `:259`: with the home
held and its scratch state unparseable it answers `error: while parsing
a flow sequence…`, rc 1 — about the holder's file — where a parseable
state gives `refused: the engine home is busy…`, rc 4.

## Proposal

1. **A:** add `UnicodeDecodeError` to the seven handler tuples; messages
   and exit codes unchanged.
2. **B:** in `validate_state`, before the `seen_ids` test, mirror the
   faction rule — refuse a place id that is not non-blank text with
   `place '<name>' id <id!r> must be text, not <type> — quote it in
   state.yaml (id: '<id>')`. Unquoted numeric place ids are refused too.
3. **C:** one predicate, "reads as an int": in `effects.py`
   `re.fullmatch(r"\d+", s)` for weeks and `re.fullmatch(r"-?\d+", s)`
   for counters, converting the matched text (`\d` is exactly what
   `int()` accepts); in `why.py:139`, `args[0].isdecimal()`.
4. **D:** `_cmd_report` and `_cmd_changes_locked` run
   `read_shape_errors(state)` after loading and refuse with `error: …`,
   rc 1, as `views.py:223-227` does.
5. **E:** `heard` iterates `state.get("rumors") or []`, and
   `read_shape_errors` reports a non-list `rumors`.
6. **F:** the extract branch reads the notes first, then does the state
   load, shape gate, extract and pending write inside one
   `standalone_home_lock()` block — the order `--apply` has
   (`:217-223`). Lands after 114, which edits the adjacent read.
7. Out of scope: hardening `effects._apply_one` against a null
   `applied_effects` (D's gate closes every CLI path); auto-repair.

## Acceptance criteria

- [ ] A — every listed CLI returns its normal error code on a cp1252
      state, `tick.py --live` included, with `tick.llm.propose` and
      `narrate_week` stubbed to raise so a regression cannot spend — pinned by `agentic-simulator/tests/test_seam_fixes.py::test_clis_report_a_non_utf8_state_readably`
- [ ] B — `validate_state` names the place and the quoted fix, and `tick.run_live` exits 2 before any spend — pinned by
      `agentic-simulator/tests/test_hand_edit_tolerance.py::test_a_non_text_place_id_is_refused_before_any_spend`
- [ ] C — pinned by `agentic-simulator/tests/test_effects.py::test_digit_lookalikes_and_double_minus_are_refused_not_crashes`
      and `agentic-simulator/tests/test_why.py::test_a_superscript_week_is_a_usage_error_not_a_traceback`
- [ ] D — pinned by `agentic-simulator/tests/test_projects.py::test_cli_refuses_null_meta_and_null_applied_effects_naming_the_shape`
- [ ] E — pinned by `agentic-simulator/tests/test_rumors.py::test_heard_tolerates_a_null_rumors_list`
      and `agentic-simulator/tests/test_hand_edit_tolerance.py::test_null_rumors_is_refused_by_the_read_paths_naming_it`
- [ ] F — pinned by `agentic-simulator/tests/test_home_lock.py::test_ingest_extract_refuses_a_held_home_before_reading_its_state`

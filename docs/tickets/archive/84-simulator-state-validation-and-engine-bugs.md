# 84 — Fix simulator state validation, effects/projects/scheduler/tick/rumors/goals/ingest bugs

**Status:** completed (2026-12-02)
**Priority:** P2 — validator gaps crash ticks after LLM spend; `effects.py`/`projects.py`/`scheduler.py`/`goals.py`/`rumors.py` logic bugs; Windows standalone `UnicodeEncodeError`
**Area:** `agentic-simulator/src/store.py`, `agentic-simulator/src/effects.py`, `agentic-simulator/src/projects.py`, `agentic-simulator/src/scheduler.py`, `agentic-simulator/src/tick.py`, `agentic-simulator/src/rumors.py`, `agentic-simulator/src/goals.py`, `agentic-simulator/src/consistency.py`, `agentic-simulator/src/why.py`, `agentic-simulator/src/ingest.py`, `agentic-simulator/src/events.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Validator gaps causing post-LLM-spend crashes (`store.py:210-221, 261-530`, `consistency.py:191, 214, 217`, `projects.py:370, 390, 672`, `tick.py:222, 230, 324`):**
   - Explicit YAML `null` values (`secret:`, `completion.effects:`, `rumors:`, `meta.applied_effects:`, `meta.rng_seeds:`, `events:`, `projects:`, `resources:`), non-string `knows`/`faction.name`/`event.text`/`rumor.id`, non-iterable `place_ids`/`known_to`, negative `meta.clock.week`, and scalar `districts` pass `validate_state()` / `read_shape_errors()` and crash mid-tick (often after LLM spend).
   - `store.py:478-480` treats integer `week: 0` transmissions as falsy (rejecting valid week 0) while accepting `"three"` (crashing `views.py:52`/`rumors.py:116`). `places_of()` silently drops malformed entries when >=1 valid place exists.
2. **`effects.py` crashes & batch bugs (`effects.py:148, 196-205, 241-305, 435-488`):**
   - `set_project_progress`/`set_project_status` return early at line 205, skipping the `reason` check and crashing `_apply_one` (`KeyError`/`"None"`).
   - `validate_effect` strips `effect["type"]`, but `_validate_project_effect` and `_apply_one` test raw `effect["type"]` (whitespace-padded types misroute/crash).
   - `apply_session_record` drops top-level `source` when calling `apply_effects`, fails to match numeric faction IDs, crashes on non-iterable `events`/`effects`, and coerces `bool` `expected_before` via `int(bool)`.
   - Calling `completion_pass()` after each individual effect inside `_apply_one` breaks simultaneous-overlap blocking and silently discards blocked findings.
3. **`projects.py` partial mutation & validation bugs (`projects.py:198-214, 537-547, 668-717, 781-838, 1037-1073`):**
   - `apply_operations` mutates `state` in place before validating later ops; line 790 crashes with `AttributeError` before checking `isinstance(op, dict)`; `_op_create` permits duplicate IDs and direct `status: "completed"` while enforcing `one_active_clause` on paused/abandoned creates; hand-edited multi-effect projects without `slot` collide on `f"{pid}:x"` and permanently block completion; `_cmd_changes_locked` crashes on empty `state.yaml`; `work_project` is allowed on already-full blocked projects.
4. **`scheduler.py`, `rumors.py`, `goals.py`, `consistency.py`, `why.py`, `ingest.py`, `tick.py`, and Windows standalone seam bugs:**
   - `scheduler.py:56`: self-mentions in a faction's own event text lack `ev.get("actor") != fid`, triggering `+2 targeted last week` permanently; line 32 omits `.lower()` on `faction["id"]`; `_WORD_RE` misses hyphens/Unicode; `scheduler.py` omits `sys.path.insert`.
   - `rumors.py:32-90`: alphabetical `candidates[0]` permanently starves 4th+ factions; `len()+1` collides IDs after hand-deletion; contested winners don't add rival `vs` to `heard_by`.
   - `goals.py:78-80, 116-124`: slices `rumors[:20]` (20 **oldest**) instead of newest 20; non-list truthy `updates` crashes.
   - `consistency.py:108-163`: `place_words` and `generic_words` are not plural-folded/lowercased (false positives on plural districts), and explicit `generic_words: []` is overridden by `_DEFAULT_GENERIC`.
   - `tick.py:104, 124-127, 211-230, 372-379, 445-561`: mutates `state` in place before `WeekAborted`; hardcodes `STATE_FILE` for `base_state_sha`; non-atomic `save_replay`/`write_chronicle`; early `TITLE:` line wipes prose; unescaped `|`/`\n` breaks Markdown table; `replay_verify` crashes on bad `seed`/`margin` and leaves `resolve._rng` corrupted; dict-order tie bias in `step_resource`; count-based `event_id` collisions; stale `world/state.yaml` error text.
   - `why.py:41-86, 130-147`: `find_event` returns only first matching event (masked by pre-ingested notes); stopword-less `_tokens` fabricates causal links; unguarded state reads crash.
   - `ingest.py:63-78, 124-132, 251-255`: crashes on non-dict pending file or missing `factions`/`name`; injects Tasospon aliases on explicit `aliases: {}`; writes `pending-week-*.yml` unlocked, non-atomically, without `mkdir`, silently clobbering existing edits; wrong `argv[0]` print.
   - `store.py:32-35, 95, 569-576`: standalone Windows CLIs crash with `UnicodeEncodeError` printing `—`/`…`; import-time frozen paths; `STUDIO_ENGINE_HOME_HELD=0` disables lock; brief 150ms `os.replace` retry without `fsync`.

## Proposal

1. `store.py`: tighten `validate_state()` and `read_shape_errors()` to reject `null` containers, non-string `secret`/`knows`/`name`/`text`/`id`, scalar `districts`, negative `clock.week`, and non-int transmission `week` (accepting `week: 0` cleanly); check `STUDIO_ENGINE_HOME_HELD in ("1", "true", "yes")`; resolve paths at call time; extend `save_state` retry backoff + `fsync`; reconfigure UTF-8 stdout/stderr cleanly on CLI entry points.
2. `effects.py`: require `reason` on project effects; normalize/strip `effect["type"]` once; forward top-level `source` into `apply_effects`; run `completion_pass()` once *after* the full batch and surface blocked completions; match stringified stripped actor IDs and reject `bool` as `int`.
3. `projects.py`: validate all operations against a deep copy before committing to `state`; check `isinstance(op, dict)` before `.get()`; reject duplicate IDs and direct `completed` on create; scope `one_active_clause` to `active` creates; assign unique slot indexes when `slot` is omitted in `completion_pass`; reject `work_project` on full blocked projects; validate state shape in `_cmd_changes_locked`.
4. `scheduler.py` / `rumors.py` / `goals.py` / `consistency.py` / `why.py` / `ingest.py` / `tick.py`:
   - Guard `ev.get("actor") != fid` on `scheduler.py:56`, lowercase IDs, handle hyphenated/Unicode names, add `sys.path.insert`.
   - Rotate or pick least-heard/RNG candidate in `rumors.spread()`, derive monotonic max+1 rumor IDs, add `vs` to `heard_by` on all contested events.
   - Slice `rumors[-RUMOR_WINDOW:]` and validate `isinstance(items, list)` in `goals.py`.
   - Fold/lowercase `place_words`/`generic_words` and respect explicit `generic_words: []` (`is not None`) in `consistency.py`.
   - Deep-copy before mutating in `tick.run_live()`, accept explicit state path/bytes for `base_state_sha`, write replays/chronicles atomically, parse `TITLE:` only from the trailing line (preserving `[truncated]`), escape `|`/`\n` in chronicle tables, and validate `seed`/`margin` in `replay_verify` (restoring `resolve._rng` in `finally`).
   - Filter stopwords and support matching week action events in `why.py`; guard `read_pending`/`faction_tokens`, respect explicit `aliases: {}`, and lock/mkdir/atomic-write (refusing silent clobber unless `--force`) in `ingest.py`.

## Acceptance criteria

- [x] `validate_state()` rejects null containers (`secret: null`, `rumors: null`, `completion.effects: null`), scalar `districts`, non-string `knows`, and negative weeks, while accepting `week: 0` transmissions — pinned by `agentic-simulator/tests/test_store.py::test_validate_state_catches_null_containers_and_week_zero`
- [x] `effects.py` requires `reason` on project effects, handles padded `type`, preserves top-level `source`, and runs `completion_pass()` once post-batch — pinned by `agentic-simulator/tests/test_effects.py::test_effects_reason_source_and_post_batch_completion`
- [x] `projects.apply_operations()` is atomic on partial failure, rejects duplicate IDs/direct `completed`, and completes multi-effect projects missing `slot` — pinned by `agentic-simulator/tests/test_projects.py::test_projects_atomic_ops_create_guards_and_slot_uniqueness`
- [x] `scheduler.py` ignores a faction's own events for `targeted last week`; `goals.digest()` uses the 20 newest rumors; `rumors.spread()` reaches 4th+ factions and prevents deleted-ID collisions — pinned by `agentic-simulator/tests/test_scheduler.py::test_self_mention_never_triggers_targeted`, `test_goals.py::test_digest_uses_newest_rumors`, and `test_rumors.py::test_spread_no_starvation_and_monotonic_ids`
- [x] `tick.run_live()` leaves caller state untouched on `WeekAborted`, writes replays/chronicles atomically, preserves prose on early `TITLE:`, and `replay_verify` handles malformed seeds cleanly — pinned by `agentic-simulator/tests/test_tick.py::test_tick_abort_immutability_title_and_replay_guards`

## Implementation notes (2026-12-02)

- `agentic-simulator/src/store.py`:
  - Tightened `validate_state()` and `read_shape_errors()` to reject explicit null containers (`secret: null`, `rumors: null`, `projects: null`, `completion.effects: null`, `meta.applied_effects: null`, `meta.rng_seeds: null`), malformed `places` entries, scalar `districts`, non-string `knows`/`name`/`goal`/`text`/`rumor.id`, negative `clock.week`, and non-int transmission `week` while accepting `week: 0`.
  - Added call-time path helpers, `configure_stdio()` for UTF-8 Windows CLI output, strict truthiness check on `STUDIO_ENGINE_HOME_HELD`, and `write_text_atomic()` with `fsync` + 5-attempt Windows replace retry.
- `agentic-simulator/src/effects.py`:
  - Required non-empty `reason` on project effects, normalized padded `effect["type"]`, rejected `bool` as `expected_before`, validated `events`/`effects` list shapes, matched stringified faction IDs, forwarded top-level `source` into `apply_effects()`, and ran `completion_pass()` once post-batch (while rejecting same-batch status rewrites on projects already pushed to target).
- `agentic-simulator/src/projects.py`:
  - Made `apply_operations()` atomic via deep copy, checked `isinstance(op, dict)` before `.get()`, rejected duplicate IDs and direct `status: "completed"` on create, scoped `one_active_clause` to `active` creates, generated unique fallback slots (`slot-1`, `slot-2`, ...) in `completion_pass()`, rejected `work_project` on already-full projects, and guarded empty `state.yaml` in `_cmd_changes_locked()`.
- `agentic-simulator/src/scheduler.py`, `rumors.py`, `goals.py`, `consistency.py`, `why.py`, `ingest.py`, `tick.py`:
  - Guarded self-mentions (`ev.get("actor") != fid`), lowercased faction IDs, added Unicode/hyphenated tokenization and `sys.path.insert` in `scheduler.py`.
  - Balanced `rumors.spread()` by fewest live rumors held (alphabetical tie-break), used monotonic max+1 rumor IDs, and added contested rivals to `heard_by` on wins too.
  - Sliced newest 20 rumors (`[-RUMOR_WINDOW:]`) and guarded non-list `updates` in `goals.py`; folded/lowercased `place_words`/`generic_words` and honored explicit `generic_words: []` in `consistency.py`; filtered stopwords and preferred resolved week events in `why.py`; guarded `read_pending`/`faction_tokens`, honored explicit `aliases: {}`, and locked/atomically wrote `pending-week-*.yml` with `--force` protection in `ingest.py`.
  - Deep-copied state in `tick.run_live()` so `WeekAborted` leaves caller state untouched, wrote replays/chronicles atomically, preserved prose on early `TITLE:` and `[truncated]`, escaped `|`/`\n` in chronicle tables, sorted resource ties deterministically, used monotonic `event_id`s, and validated `seed`/`margin` + restored `resolve._rng` in `replay_verify()`.
- Verified with 275 passed tests in `agentic-simulator/tests`.

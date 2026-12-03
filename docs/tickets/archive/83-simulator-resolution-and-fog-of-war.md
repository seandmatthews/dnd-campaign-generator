# 83 — Fix simulator resolution (Rule v3 / `state=None`), fog-of-war leaks, and prompt injection

**Status:** completed (2026-12-02)
**Priority:** P1 — Rule v3 is broken by `consolidate_outcomes`; restricted projects leak into rumors and public chronicle; scalar `known_to` leaks private facts; indirect prompt injection & broken LLM retry
**Area:** `agentic-simulator/src/resolve.py`, `agentic-simulator/src/tick.py`, `agentic-simulator/src/rumors.py`, `agentic-simulator/src/projects.py`, `agentic-simulator/src/effects.py`, `agentic-simulator/src/views.py`, `agentic-simulator/src/llm.py`, `agentic-simulator/src/goals.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Rule v3 broken by `consolidate_outcomes` (`agentic-simulator/src/resolve.py:144-169, 278-297, 310-316`, `tick.py:169-190`, `projects.py:560-590`):**
   - When Faction B proposes `intent: work_project` (`target: self`) and Faction A launches an ordinary attack targeting B, `resolve_tick()` records B's defensive contest outcome with `defensive: False` and B's unrelated `work_project` action text, AND also appends B's uncontested `work_project` outcome.
   - `consolidate_outcomes()` only skips `o.get("defensive")`, collapsing the two outcomes by worst margin. If A beats B (`-2`) while B's `work_project` succeeds (`+3`), `projects.week_deltas` awards **0 progress** (letting an ordinary attack suppress a project without sabotage) and `tick.apply_outcomes` writes `"Build the ferry — failed (contested vs A)"`.
2. **`resolve_tick(proposals, state=None)` skips ALL contests (`resolve.py:214-239, 306-312`):**
   - When `state is None`, `faction_map = {}`, causing `if target not in faction_map: continue` (line 231) and `_is_attack` (line 308) to skip every contest — even mutual attacks (`A->B` and `B->A`).
   - Also, mutual-contest tie-breaking (`lines 228-238, 276`) gives later-listed factions in `state["factions"]` a permanent defender tie-win advantage.
3. **Fog-of-war & secret leaks (`rumors.py:25-53`, `projects.py:710, 732-758`, `effects.py:295-303`, `tick.py:319-324, 522-525`, `llm.py:554-560`, `views.py:74-75`):**
   - **Rumor mill leak:** When a `restricted` project completes, `_effects.apply_effects()` appends audit events containing raw DM `reason` (with no `public_action`). `rumors.spawn_from_events()` immediately sweeps all non-world events for that week and turns secret completion reasons (and DM session effects, including `set_field` on `secret`) into `eyewitness` rumors broadcast to rivals.
   - **Chronicle narrator leak:** `tick.py:523` passes raw `outcomes` (carrying private `o["action"]` instead of `public_action`) directly to `llm.narrate_week()`, leaking restricted project actions into public chronicle prose above `---`.
   - **Scalar `known_to` substring leak:** `views.py:75` evaluates `faction_id in known_to`; if a hand-edited fact sets scalar `known_to: "iron_guild"`, `"iron" in "iron_guild"` is `True`, leaking the fact to another faction (and an integer crashes with `TypeError`).
4. **Indirect prompt injection, `public_action` smuggling, template injection, and dead retry feedback (`llm.py:237-242, 297-305, 360-363, 430, 489, 529-543`, `goals.py:44-72, 111-114`):**
   - Prompts concatenate instructions and untrusted campaign/rumor/note data in a single `role: "user"` message without untrusted-data framing or length/newline caps on `action` (allowing cross-faction rumor worms and ```` ``` ```` fence breakout in `goals.py`).
   - `render_prompt()` chains `.replace()` sequentially — a faction name containing `{{FACTION_VIEW}}` expands the full YAML view inside `{{FACTION_NAME}}` and `{{LEADER}}`.
   - `_validate_project_action()` returns early for `intent == "ordinary"` without removing `public_action`, letting ordinary actions spoof arbitrary rumor claims (or non-string YAML objects) into `state["events"]`.
   - `llm.propose()` attempt 2 (`line 531`) appends only `"Reply with the YAML block ONLY."` without sending `last_error`, wasting retry calls.
   - `if actual_resources:` (`line 489`) is `False` when `resources: {}`, bypassing resource clamping for a free `+5` roll bonus.

## Proposal

1. `resolve.py`:
   - Mark any contest outcome where the defender did **not** target the attacker (`not _is_attack(defender_proposal)` or inactive) with `defensive: True` and defensive action text, so `consolidate_outcomes()` never lets a defensive roll overwrite an active defender's own non-attack action (including `work_project`).
   - When `state is None`, populate `faction_map` keys from `by_actor` so mutual/targeted contests between proposers still resolve.
   - Break mutual-contest attacker/defender symmetry cleanly (e.g., deterministic RNG coin flip via `resolve._rng` rather than roster order).
2. Fog-of-war isolation:
   - Tag `effects.py` audit events (and DM session effects / restricted completion effects) with `internal: True` (or `private: True`) and exclude internal/DM-only/pre-ingested events from `rumors.spawn_from_events()`.
   - Pass sanitized outcomes (substituting `public_action` for `action` on restricted projects) to `llm.narrate_week()`.
   - In `views.py:74-75`, require `isinstance(known_to, list)` (ignoring/warning on non-list `known_to`).
3. Prompt hardening & LLM validation:
   - Use system/user message separation (or explicit untrusted-data boundary markers), cap/sanitize single-line `action` length and strip control chars/code fences in `_validate()`, use single-pass regex substitution in `render_prompt()`, strip `public_action` for `intent == "ordinary"`, send `last_error` in `llm.propose()`'s retry prompt, and run resource clamping whenever `isinstance(actual_resources, dict)` (even when empty `{}`).

## Acceptance criteria

- [x] An ordinary attack on a faction running `work_project` never zeroes out its successful project roll or mislabels its event as contested — pinned by `agentic-simulator/tests/test_resolve.py::test_rule_v3_ordinary_attack_does_not_overwrite_work_project`
- [x] `resolve_tick(proposals, state=None)` resolves mutual attacks between proposers — pinned by `agentic-simulator/tests/test_resolve.py::test_resolve_tick_state_none_resolves_mutual_contests`
- [x] Restricted project completion effects and DM session effects never spawn rumors; restricted project private actions never enter `narrate_week()`'s prompt — pinned by `agentic-simulator/tests/test_projects.py::test_restricted_project_never_leaks_to_rumors_or_narrator`
- [x] Scalar `known_to: "iron_guild"` does not match faction `"iron"` in `views.faction_view()` — pinned by `agentic-simulator/tests/test_views.py::test_scalar_known_to_never_substring_matches`
- [x] `render_prompt()` uses single-pass substitution, ordinary actions strip `public_action`, `propose()` retry includes `last_error`, and `resources: {}` clamps committed resources to `none` (dropped) — pinned by `agentic-simulator/tests/test_llm.py::test_prompt_hardening_retry_feedback_and_empty_resources_clamp`

## Implementation notes (2026-12-02)

- `agentic-simulator/src/resolve.py`:
  - Marked contest defender outcomes as `defensive: True` with defensive action text (`f"defend against {attacker}"`) whenever the defender did not target the attacker (except direct `sabotage_project` clashes on the same `project_id` the defender is working), so `consolidate_outcomes()` never lets an ordinary attack clobber an active defender's `work_project` or non-attack event.
  - Populated `faction_map` from `by_actor` when `state is None` so mutual/targeted contests still resolve.
  - Broke ties on symmetric mutual attacks via `_rng.choice((True, False))` instead of roster/proposal order.
- `agentic-simulator/src/effects.py`, `rumors.py`, `tick.py`, `views.py`:
  - Tagged `effects.py` audit events with `internal: True` and excluded `internal`/`private`/`effect`/`dm_only` events in `rumors.spawn_from_events()`.
  - Added `_public_outcomes_for_narrator()` in `tick.py:write_chronicle()` to substitute `public_action` (or generic private-undertaking text) on restricted project outcomes passed to `llm.narrate_week()`.
  - Required `isinstance(known_to, list)` in `views.py:facts_for()`.
- `agentic-simulator/src/llm.py`, `goals.py`:
  - Added single-pass `_PROMPT_PLACEHOLDER_RE` substitution and untrusted-data framing in `render_prompt()` (and `goals.py` fence neutralization + untrusted-data notice), optional `system` message in `complete()`, single-line length/fence sanitization on `action`/`public_action`, stripping of `public_action` on ordinary actions, `last_error` feedback on `propose()` retry, and `isinstance(actual_resources, dict)` clamping so empty `{}` resources cannot bypass clamping.
- Verified with 268 passed tests in `agentic-simulator/tests`.

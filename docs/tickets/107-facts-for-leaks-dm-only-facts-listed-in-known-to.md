# 107 — `facts_for` shows a faction a `dm_only` fact that still lists it in `known_to`

**Status:** proposed
**Priority:** P1 — fog-of-war leak into an LLM prompt: a DM-only secret reaches a faction it was once addressed to
**Area:** `agentic-simulator/src/views.py`, `agentic-simulator/tests/test_views.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`views.facts_for` (`views.py:56-78`) decides with one condition
(`views.py:74-77`):

    known_to = fact.get("known_to")
    known_match = isinstance(known_to, list) and faction_id in known_to
    if fact.get("visibility") == "public" or known_match:
        out.append({"id": fact.get("id"), "text": text})

Nothing looks at `visibility == "dm_only"`. The function's own docstring
promises "Everything else — dm_only, superseded, or addressed to a rival
— is invisible here" (`views.py:57-60`), and the studio's compile step
emits only `public` and `restricted` entries — "dm_only and superseded
facts never reach the engine" (`studio/knowledge.py:467-487`). A
`dm_only` entry in `state.yaml` is therefore a hand edit: a fact demoted
by hand keeps its `known_to` list.

Reproduced at `def5101` with
`knowledge: [{id: k1, visibility: dm_only, known_to: [mint], status: current, text: "DM SECRET: …"}]`:
`views.facts_for(state, "mint")` returns k1, and
`faction_view(state, "mint")["facts_you_know"]` carries it into the YAML
the faction prompt embeds.

No gate sees it: `validate_state` (`store.py:310-599`) and
`read_shape_errors` (`store.py:602-646`) never read `knowledge`.
`public_facts` (`views.py:178-197`), the chronicler's path, is already
safe. `test_facts_visibility_public_restricted_and_dm_only`
(`tests/test_views.py:73-74`) covers dm_only with `known_to: []` only.

## Proposal

1. In `facts_for`, after the `status` filter (`views.py:69-70`) and before
   the text check:

        if fact.get("visibility") == "dm_only":
            continue  # the DM's copy: known_to never promotes a dm_only fact

   Nothing else changes: `public` reaches every faction, and any other
   visibility with the faction in `known_to` reaches that faction — the
   compiled `restricted` shape (`studio/knowledge.py:482-485`).
2. Extend the docstring by one clause: a `dm_only` fact is invisible even
   when a stale `known_to` still lists the faction.
3. Out of scope: validating `knowledge` in `validate_state` (a stale
   `known_to` is harmless once the reader enforces the boundary, and a
   refusal would block `--live` over it); recompiling stale state in the
   studio; `public_facts`. The new test joins the file's `__main__` list.

## Acceptance criteria

- [ ] A `dm_only` fact listing the faction in `known_to` is absent from
      `facts_for` and from `faction_view` — for the listed faction and
      for every other — pinned by
      `agentic-simulator/tests/test_views.py::test_dm_only_fact_listing_the_faction_stays_with_the_dm`
- [ ] A `restricted` fact with `known_to: [mint]` still reaches mint
      after the change, so the fix narrowed exactly one shape — pinned by
      the same `agentic-simulator/tests/test_views.py::test_dm_only_fact_listing_the_faction_stays_with_the_dm`
- [ ] The compiled shapes are otherwise untouched — the existing
      `agentic-simulator/tests/test_views.py::test_facts_visibility_public_restricted_and_dm_only`
      and `agentic-simulator/tests/test_views.py::test_public_facts_chronicler_boundary`
      pass unedited

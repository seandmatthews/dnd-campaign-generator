# 108 — the three LLM clients drift: `check.py` ignores `LLM_MAX_CALLS` in llm.env, and none guards `usage`

**Status:** proposed
**Priority:** P1 — `check.py --llm` silently spends past a lower `LLM_MAX_CALLS` set in llm.env; section 2 is P3
**Area:** `verification/check.py`, `agentic-simulator/src/llm.py`, `studio/llm_client.py`, `llm.env.example`, `verification/tests/test_check.py`, `agentic-simulator/tests/test_llm.py`, `studio/tests/test_llm_config.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

**1. The cap (P1).** `check.env_limit` (`check.py:444-452`) is
`raw = (os.environ.get("LLM_MAX_CALLS") or "").strip()` → `max(1, int(raw))`
or `None`, so `begin_run` (`check.py:464`) falls back to a flat 24.
Both twins — `llm.env_limit` (`llm.py:250-252`),
`llm_client.env_limit` (`studio/llm_client.py:267-269`) — read llm.env
second: `if not raw:` then
`raw = str(read_env_file(env_file).get("LLM_MAX_CALLS") or "").strip()`.
`check.py` has `read_env_file` (`:331-351`) but calls it only from
`resolve_config` (`:417`): the file governs endpoint, key and model,
not the cap. Reproduced at `def5101` with a copy of llm.env holding
`LLM_MAX_CALLS=3` and the variable unset: `check.begin_run();
check.run_usage()` gives `{'limit': 24}`;
`llm.env_limit(env_file=<same file>)` gives `3`. The studio path is
exposed too: `engines.run_check(llm=True)` (`studio/engines.py:515-535`)
launches `check.py --llm` with the child env `{**os.environ, **merged}`
(`:405`). Two comments claim the opposite: `check.py:39-44` ("one
llm.env governs all three clients") and `:445-447` ("same semantics as
the engine's llm.env_limit").

**2. `usage` (P3).** All three meter with the same unguarded lines
(`llm.py:319-321`, `check.py:562-564`, `studio/llm_client.py:339-341`):
`usage = data.get("usage") or {}` then
`b["tokens"] += int(usage.get("total_tokens") or 0)`. Reproduced through
`llm.complete` and `check._complete`: `"usage": "many"` raises
`AttributeError`, `{"total_tokens": "abc"}` `ValueError`,
`{"total_tokens": {"a": 1}}` `TypeError`. No CLI dies: check.py's call
sites catch `Exception` (`:765-769`, `:868-872`) and file a "pass
failed" finding; `llm.propose` (`llm.py:653-657`) catches it, pays one
retry, raises "failed twice", and `tick.py:285-288` records
`HOLDS (proposal failed: …)` with the week written — so the re-raise at
`tick.py:279-284` ("an engine bug must crash the week BEFORE more spend")
never sees it.

## Proposal

1. `check.py`: `def env_limit(env_file=None)`, then after the environment
   read the twins' two lines quoted above with `read_env_file(env_file)`.
   `begin_run` is unchanged, both comments become true, and
   `llm.env.example:45-46` names the `check.py --llm` run among the
   capped ones.
2. All three clients get one shape rule, an identical copy in each (D1),
   and call `b["tokens"] += _metered_tokens(data.get("usage"))`; the
   token log lines (`llm.py:322-325`, `studio/llm_client.py:342-346`)
   print only for a dict `usage`:

        def _metered_tokens(usage):
            if not isinstance(usage, dict):
                return 0
            try:
                return int(usage.get("total_tokens") or 0)
            except (TypeError, ValueError):
                return 0

3. Parity test in the fast tier (`run-tests.py` runs `pytest
   studio/tests`): a new test in `studio/tests/test_llm_config.py` loads
   `agentic-simulator/src/llm.py` and `verification/check.py` by path
   (`importlib.util.spec_from_file_location`, as
   `studio/tests/test_system.py:238` does for `run-tests.py`) and asserts
   the three `env_limit(env_file=f)` agree — env unset / set / garbage
   × file absent / `3` / garbage — with `LLM_MAX_CALLS` pinned in the
   environment first so no import-time meter reads the real llm.env.
4. Out of scope: the ceilings' defaults; `llm.propose`'s blanket
   handler, the designed dead-provider degrade; the studio's child env.

## Acceptance criteria

- [ ] `LLM_MAX_CALLS` in llm.env caps a `check.py --llm` run and the
      environment still wins — pinned by
      `verification/tests/test_check.py::LLM_MAX_CALLS in llm.env caps the run; the environment still wins`
- [ ] The three clients resolve the cap identically, signature included —
      pinned by `studio/tests/test_llm_config.py::test_llm_env_max_calls_resolves_identically_in_all_three_clients`
- [ ] Malformed `usage` meters zero and never raises in all three
      clients — pinned by
      `agentic-simulator/tests/test_llm.py::test_malformed_usage_meters_zero_and_never_raises`,
      `verification/tests/test_check.py::malformed usage meters zero tokens and never raises`,
      and `studio/tests/test_llm_config.py::test_malformed_usage_meters_zero_and_never_raises`
- [ ] A well-formed `usage` still meters — the existing rows
      `verification/tests/test_check.py::the spent call is metered` and
      `verification/tests/test_check.py::ceiling stops between calls` pass unedited

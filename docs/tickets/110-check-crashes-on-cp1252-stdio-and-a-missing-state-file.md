# 110 — `check.py` dies on a legacy-code-page stdio and on a missing `--state` path

**Status:** proposed
**Priority:** P2 — a readable crash on Windows: the report dies mid-print, and a mistyped `--state` is a traceback
**Area:** `verification/check.py`, `verification/tests/test_check.py`, `agentic-simulator/AGENTS.md`, `agentic-simulator/tests/test_llm.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

**1. No stdio reconfiguration.** `check.py` contains no `configure_stdio`
and no `reconfigure`. Ticket 95 added it to the remaining engine CLIs
and its Implementation notes say "`verification/check.py` itself still
needs `configure_stdio()` (filed separately)" — no such ticket existed
at verification (`docs/tickets/` then held only ticket 98). `main`
prints file paths and finding notes at `check.py:820-824`, `:832-834`,
`:878-882`.

Reproduced at `def5101` on a cp1252 machine, stdout piped:
- `check.py <dir-containing-🔥>\page.md --out <tmp>` → rc 1,
  `UnicodeEncodeError: 'charmap' codec can't encode character
  '\U0001f525' in position 74` (the print at `:882`);
- the engine tests' own emulation (`PYTHONUTF8=0`,
  `PYTHONIOENCODING=cp437`, as `agentic-simulator/tests/test_stdio_encoding.py`),
  an em-dash in a finding note → rc 1, `… '\u2014' in position 150`
  (`:834`).

Controls: the same em-dash on the default cp1252 pipe exits 0, as does
stdio forced to UTF-8 — the crash needs a printed character outside the
active code page and redirected stdio. The studio path is masked
(`engines.run_py` launches children with `-X utf8`,
`studio/engines.py:169`), so the standalone CLI is the exposure.

**2. `--state <missing path>`.** `main` (`check.py:816-818`) calls
`read_text(args.state)`, which catches only `UnicodeDecodeError`
(`:73-79`): `check.py page.md --state nope.yaml` → rc 1,
`FileNotFoundError: [Errno 2] No such file or directory: '…\nope.yaml'`.
Positional paths are checked — `ap.error(f"path does not exist: {p}")`,
rc 2 (`:839-841`).

**3. A stale sentence.** `agentic-simulator/AGENTS.md:113-114`:
"`verification/check.py` predates llm.env and knows only the Z.ai steps."
False since `4fd5d62` (ticket 62): `check.py:45`
`ENV_FILE = ROOT.parent / "llm.env"`, `:331-351` `read_env_file`,
`:413-435` `resolve_config`.

## Proposal

1. Add an import-free `configure_stdio()` to `check.py` — the engine's
   `store.configure_stdio` (`agentic-simulator/src/store.py:61-71`)
   duplicated on purpose like `read_env_file` (D1) — and call it first
   in `main`:

        def configure_stdio():
            for stream in (sys.stdout, sys.stderr):
                reconf = getattr(stream, "reconfigure", None)
                if callable(reconf):
                    try:
                        reconf(encoding="utf-8", errors="replace")
                    except (OSError, ValueError):
                        pass

2. `--state`: `state_path = pathlib.Path(args.state)`; `if not
   state_path.is_file(): ap.error(f"--state path does not exist:
   {args.state}")` — exit 2, the answer positional paths get. The
   non-UTF-8 warning (`:819-821`) is unchanged.
3. `agentic-simulator/AGENTS.md:113-114`: replace the clause with
   "`verification/check.py` resolves its endpoint, key and model from
   llm.env the same way (an import-free copy of this contract)". Keep the
   closing sentence about never hardcoding a provider index.
4. Out of scope: the studio path (already UTF-8); a `--state` directory.

## Acceptance criteria

- [ ] On a cp437 stdio the real CLI prints an em-dash path intact and
      exits 0 — subprocess with `PYTHONUTF8=0`, `PYTHONIOENCODING=cp437`,
      stdout decoded as UTF-8 — pinned by
      `verification/tests/test_check.py::check.py survives a cp437 stdio and prints an em-dash path intact`
- [ ] `main` calls it before any print (source-shape row, the pin
      `tests/test_stdio_encoding.py` uses) — pinned by
      `verification/tests/test_check.py::main() calls configure_stdio before any print`
- [ ] A missing `--state` path exits 2 naming the path, no traceback —
      pinned by `verification/tests/test_check.py::--state with a missing path is a usage error, not a traceback`
- [ ] A non-UTF-8 `--state` file still warns and continues — pinned by
      `verification/tests/test_check.py::--state with a non-UTF-8 file still warns and continues`
- [ ] The stale sentence is gone and the replacement names llm.env —
      pinned by `agentic-simulator/tests/test_llm.py::test_agents_md_no_longer_says_check_py_predates_llm_env`

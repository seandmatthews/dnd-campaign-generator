# AGENTS.md

Repo-wide working rules for agents. Per-project docs live in the subprojects
(`agentic-simulator/AGENTS.md`, `dnd-mapping/AGENTS.md`, `studio/README.md`).

## Tickets: status lines & archive

Tickets live in `docs/tickets/` (finished ones in `docs/tickets/archive/`).
Every ticket starts with one status line, `**Status:**` followed by exactly
one of: `proposed`, `in-progress`, `superseded`, `completed`, `abandoned`
(plus a short note — dates, commit refs). When a ticket's status becomes
`superseded`, `completed`, or `abandoned`, move it into
`docs/tickets/archive/` in the same change; `proposed` and `in-progress`
tickets stay in `docs/tickets/`. There is no tickets index — the status
line in each file is the record. Format, numbering, and the rest of the
conventions (with the template): `docs/tickets/CONVENTIONS.md`. The
implement → verify → review → merge loop, test tiers and traps, and
severity definitions: `docs/WORKFLOW.md`.

## Kill dev processes when work concludes

Before ending a session, STOP every dev process you started or found running:
the studio server (`python run.py` in `studio/`, default port 8765), the FMG
static server (port 8642), any node watcher or engine subprocess.
A studio left running keeps serving STALE Python code after your edits (static JS
reloads, Python does not), squats the port, and inherits into the next
session as a confusing pre-existing process.

- Find listeners: `netstat -ano | grep LISTENING | grep -E ":(8765|8766|8642)"`
- Kill the tree (Git Bash): `taskkill //F //T //PID <pid>` — `//T` so child
  processes (engine subprocesses, reload workers) die with it
- Verify before signing off: re-run the netstat check — the ports must be free.

## A session that pushed ends with the `ci` run green

Before ending, confirm the `ci` run for the pushed SHA is green on all
four legs (ubuntu + windows, py3.10 + 3.11): `main` was red on every
push from 2026-10-27 to 2026-12-20 — 19 pushes — and nothing noticed.
`gh` is not installed; the public API answers unauthenticated:

    curl -s "https://api.github.com/repos/seandmatthews/dnd-campaign-generator/actions/runs?per_page=10"

Match `head_sha` against the pushed SHA; `status` / `conclusion` give
the verdict, `.../actions/runs/<id>/jobs` the per-leg results. And lint
before pushing, the way CI does it: `uv run ruff check` on the targets
WORKFLOW.md names — through uv, so the linter is the lock's pinned ruff,
the same version CI uses.

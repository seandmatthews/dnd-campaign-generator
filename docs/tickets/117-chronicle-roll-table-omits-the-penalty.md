# 117 — the chronicle roll table omits the overextension penalty

**Status:** proposed
**Priority:** P2 — the DM's review table shows arithmetic that contradicts its own margin and outcome columns
**Area:** `agentic-simulator/src/tick.py`, `agentic-simulator/tests/test_tick.py`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

`write_chronicle` renders every outcome as `roll+bonus`
(`tick.py:639-645`):

    f"| {_cell(o['actor'])} | {_cell(o['action'])} | {o['roll']}+{o['bonus']}"
    f"{' vs ' + _cell(o['vs']) if o.get('contested') else ' vs DC ' + str(o['dc'])} "
    f"| {'yes' if o.get('contested') else 'no'} | {o['margin']:+d} "

Every outcome carries a `penalty` — `resolve_action` (`resolve.py:119`),
`roll_for` and the contest rows (`:259`, `:317`) all set it, and the
overextension rule is −2 per extra front (`resolve.py:254`, `:342`) — but
the table never shows it. Reproduced at `def5101` (narration stubbed,
chronicle dir in a temp dir): an outcome with `roll 10, bonus 2, penalty
-2, dc 12, margin -2` renders

    | mint | Watch the ferry. | 10+2 vs DC 12 | no | -2 | fail |

10+2 against DC 12 reads as a hit; the row says fail, margin −2. The
chronicle is what the DM reviews in place of the prose ("one file per
week, prose + full roll table", `agentic-simulator/AGENTS.md`), and the
replay trail is the only place the penalty can be checked today.

## Proposal

1. In the `roll+bonus` cell, append the penalty whenever it is non-zero:
   `10+2-2` (a positive penalty would print `+n`; none exists today).
   Nothing else in the row changes, so the "Behind the screen" header
   and columns stay as the studio expects
   (`studio/tests/test_simulation.py:28`).
2. Out of scope: a separate penalty column (a schema change to the
   table); the outcome records and the replay trail, which already carry
   `penalty`. The new test joins the file's `__main__` runner list.

## Acceptance criteria

- [ ] A penalized uncontested row prints `roll+bonus-penalty` —
      `10+2-2 vs DC 12` — so the row's arithmetic matches its margin —
      pinned by
      `agentic-simulator/tests/test_tick.py::test_chronicle_roll_table_shows_the_overextension_penalty`
- [ ] The same test covers a penalized contested row (`17+1-2 vs
      wardens`) and a zero-penalty row byte-identical to today
      (`19+0 vs mint`) — pinned by
      `agentic-simulator/tests/test_tick.py::test_chronicle_roll_table_shows_the_overextension_penalty`

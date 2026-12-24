# 125 — A place page's "Show all history" silently stops at the oldest 200 events

**Status:** proposed
**Priority:** P2 — a place with more than 200 events shows the oldest 200, deletes the button, and never says so: the truncation disclosure reads keys the route does not return, and its copy claims "newest first"
**Area:** `studio/static/js/places.js`, `studio/API.md`, `studio/tests/test_places.py`, `studio/tests/test_api_doc.py`, `studio/tests/js/test_failure_honesty.cjs`
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23 (the slice-order point surfaced in that re-verification)

## Problem

"Show all history (N total)" on a place page fetches one all-history
slice and then decides whether to disclose truncation (`detailPanel`,
`studio/static/js/places.js:302-316`):

    const full = await S.api(S.campUrl('/places/' + encodeURIComponent(p.id) + '/events?window=all&limit=200'));
    ...
    if (full.more || (full.total != null && full.events.length < full.total)) {
      evSec.appendChild(S.el('<p class="muted place-truncated">Showing ' + ... + ' events (newest first).</p>'));
    }
    more.remove();

The route returns neither key at the top level — the counts live under
`counts` (`studio/routers/places.py:78-79`; server authoritative):

    return {"place": view["place"], "events": view["events"],
            "counts": view["counts"]["events"]}

built as `{"total": total, "returned": ..., "more": max(0, total - offset - limit)}`
(`studio/places.py:704-705`), with `limit` clamped to 200
(`routers/places.py:70`). Both operands are `undefined`, so the disclosure
has never rendered; the same function reads the detail view's shape
correctly (`v.counts.events.more`, `places.js:299`).
`git log -S'full.more' -- studio/static/js/places.js` attributes the line
to 9eee659 (ticket 86): it was added against an imagined shape. Had it
fired, it would also have lied: `_event_items` returns events in state
order — the engine only appends (`agentic-simulator/src/tick.py:182`,
`effects.py:287, 313, 550`), so the oldest come first
(`studio/places.py:692, 707`) — which makes the single slice the OLDEST
200 and the events cut off the newest. `studio/API.md` L816-817 names the
route but not its shape.

## Proposal

1. **Page until the history is whole.** "Show all history" loops
   `GET .../events?window=all&limit=200&offset=<n>` with
   `offset += counts.returned` while `counts.more > 0`, capped at 10
   pages (2,000 events), appending in order. At the cap the page says
   exactly what it shows: "Showing the first 2,000 of N events (oldest
   first) — the newest M are not shown." No line when nothing is cut.
2. **Pin the shape where it is produced.** A pytest contract test drives
   the real route and asserts the exact body — the JS test's fetch stub
   mirrors that body (same numbers, both pages), never an invented one.
3. **Document the shape** on the `GET .../places/{id}/events` line of
   `studio/API.md` (L816-817).

Out of scope: per-page UI and a visible offset control; raising the 200
clamp; any route change.

## Acceptance criteria

- [ ] The real route reports `{place, events, counts:{total, returned, more}}` with no top-level `more`/`total`; `limit=500` clamps to 200; the slice at `offset=0` is the first 200 in state order and `offset=200` returns the rest with `counts.more == 0` — pinned by `studio/tests/test_places.py::test_events_route_reports_counts_and_pages_in_state_order` (real FastAPI client, 201 located events)
- [ ] A truncated place renders every event — 241 `.place-event` nodes for 241 events, fetched in two pages, no disclosure line — pinned by `studio/tests/js/test_failure_honesty.cjs` ("Show all history pages through counts.more until the history is whole")
- [ ] At the 10-page cap the page keeps the 2,000 fetched events and renders "Showing the first 2,000 of N events (oldest first) — the newest M are not shown." with N and M from `counts.total`; nothing renders when `counts.more` is 0 — pinned by `studio/tests/js/test_failure_honesty.cjs` ("Show all history discloses the cap honestly and stays silent when whole")
- [ ] `studio/API.md` documents the `/events` response shape — pinned by `studio/tests/test_api_doc.py::test_place_events_doc_names_the_counts_shape`
- [ ] Manual click-through (WORKFLOW.md): on a scratch campaign whose `simulation/state.yaml` carries 241 events with one `place_ids` value, open that place and click "Show all history" — 241 lines, oldest first.

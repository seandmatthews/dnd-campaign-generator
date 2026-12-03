"""DM briefing + player disclosure (Phase 6): deterministic, no LLM pass.

The DM briefing answers "what do I need on screen at the table?": approved
changes in a week range, affected factions, unresolved decisions (stale
facts, pending reviews, a pending proposal — always LABELED as pending,
never as canon), and links to the supporting records. It is capped: the
first ten items with an honest "N more not shown" count — never a silent
truncation of history.

The player handout is the separate, deliberate step: a DM reveal moves a
fact's approved text into the party-disclosure record, and the handout
contains ONLY what was revealed. An empty disclosure set produces an empty
handout with an explanation — never a fallback to the DM briefing. Private
goals, mechanical tables, faction-only knowledge, pending proposals, and
file titles that would leak secrets have no path into this export. Public
in-world is not automatically party-known: the reveal IS the discovery.
"""

import datetime
import logging

import knowledge
import spine

log = logging.getLogger("studio.briefing")

BRIEFING_CAP = 10
DISCLOSURE_FILE = "simulation/party-knowledge.yaml"
DISCLOSURE_SCHEMA = 1


# ------------------------------------------------------------------ briefing


def _is_int_week(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _page_ref(name: str, actor: str, pages_by_id: dict | None = None,
              pages_by_name: dict | None = None):
    """The entity page for an actor, when one exists — wiki-link label only
    (the file name IS the page title, which is public canon by design)."""
    if pages_by_id is not None and pages_by_name is not None:
        hit = pages_by_id.get(actor) or pages_by_name.get(str(actor).lower())
        if hit:
            return {"type": "page", "file": hit["file"], "label": hit["name"]}
        return None
    try:
        for p in spine.entity_pages(name):
            if p["id"] == actor or p["name"].lower() == str(actor).lower():
                return {"type": "page", "file": p["file"], "label": p["name"]}
    except Exception:  # noqa: BLE001 — refs are best effort
        return None
    return None


def _chronicle_ref(name: str, week, chronicles_by_week: dict | None = None):
    if chronicles_by_week is not None:
        c = chronicles_by_week.get(week)
        if c:
            return {"type": "chronicle", "file": c["file"],
                    "label": f"week {week} — {c['title']}"}
        return None
    for c in spine.chronicles(name):
        if c["week"] == week:
            return {"type": "chronicle", "file": c["file"],
                    "label": f"week {week} — {c['title']}"}
    return None


def build(name: str, since_week: int = 0, focus=None,
          today=None) -> dict:
    """The DM briefing as structured items + markdown. Deterministic: same
    campaign state (+ same date, when the caller pins one — prep does, so
    its byte-identical contract survives a midnight crossing a quest due
    date) — same briefing."""
    state = spine.load_state(name)
    clock = (state.get("meta") or {}).get("clock") or {}
    current_week = clock.get("week")
    focus = [str(f).strip() for f in (focus or []) if str(f).strip()]
    items = []

    # Load entity pages and chronicles ONCE per build() call (sharing the
    # vault index with quests.briefing_section below) instead of re-parsing
    # the vault/chronicles on every event (O(P+C+E) vs O(E*(P+C))).
    pages_by_id: dict = {}
    pages_by_name: dict = {}
    chronicles_by_week: dict = {}
    idx_loaded = False
    try:
        import links
        idx = links.build_index(name)
        for p in idx.get("pages") or []:
            if not isinstance(p, dict):
                continue
            src = p.get("source")
            if src == "entity":
                pid = p.get("id")
                if pid and pid not in pages_by_id:
                    pages_by_id[pid] = p
                pname = str(p.get("name") or "").lower()
                if pname and pname not in pages_by_name:
                    pages_by_name[pname] = p
            elif src == "chronicle":
                w = p.get("week")
                if w not in chronicles_by_week:
                    chronicles_by_week[w] = {
                        "week": w, "file": p.get("file"),
                        "title": p.get("name"),
                    }
        idx_loaded = True
    except Exception:  # noqa: BLE001 — fallback to direct loads on corrupt page
        pass

    if not idx_loaded:
        try:
            for p in spine.entity_pages(name):
                if not isinstance(p, dict):
                    continue
                pid = p.get("id")
                if pid and pid not in pages_by_id:
                    pages_by_id[pid] = p
                pname = str(p.get("name") or "").lower()
                if pname and pname not in pages_by_name:
                    pages_by_name[pname] = p
        except Exception:  # noqa: BLE001 — refs are best effort
            pass

        try:
            for c in spine.chronicles(name):
                if isinstance(c, dict) and c.get("week") not in chronicles_by_week:
                    chronicles_by_week[c.get("week")] = c
        except Exception:  # noqa: BLE001 — refs are best effort
            pass

    def relevant(text, actors):
        if not focus:
            return True
        low = str(text).lower()
        return any(a in low or a in actors for a in
                   [f.lower() for f in focus])

    # 1. approved changes: the week's events (the mechanical record)
    for ev in state.get("events") or []:
        if not isinstance(ev, dict):
            continue
        week = ev.get("week")
        if not _is_int_week(week) or week <= since_week:
            continue
        actor = str(ev.get("actor") or "world")
        if not relevant(ev.get("text"), {actor}):
            continue
        refs = [r for r in (
            _page_ref(name, actor, pages_by_id, pages_by_name),
            _chronicle_ref(name, week, chronicles_by_week)) if r]
        items.append({"kind": "event", "week": week, "actor": actor,
                      "title": ev.get("text"), "status": "canon",
                      "refs": refs})

    # 2. rumors born in the range
    for r in state.get("rumors") or []:
        if not isinstance(r, dict):
            continue
        born = r.get("born_week")
        if not _is_int_week(born) or born <= since_week:
            continue
        if not relevant(r.get("claim"), set()):
            continue
        items.append({"kind": "rumor", "week": born, "actor": None,
                      "title": r.get("claim"),
                      "detail": f"fidelity {r.get('fidelity')}",
                      "status": "canon", "refs": []})

    # 3. unresolved DM decisions — always labeled pending, never canon
    import proposals as proposal_store
    pending = proposal_store.find_pending(name)
    if pending:
        items.append({
            "kind": "proposal", "week": pending.get("proposed_week"),
            "actor": None,
            "title": f"proposal {pending.get('proposal_id')} awaiting review "
                     f"(base week {pending.get('base_week')} -> "
                     f"{pending.get('proposed_week')})",
            "detail": "proposed, NOT canon — the world has not advanced",
            "status": "pending", "refs": [],
        })
    # the knowledge read degrades the way quest pages do (P3-17): a
    # hand-mangled simulation/knowledge.yaml costs its own section — the
    # stale-fact items — never the whole briefing; the error rides as a
    # finding naming the file, rendered below like the quest findings
    knowledge_findings: list[dict] = []
    try:
        facts = knowledge.with_staleness(name, knowledge.load(name))
    except spine.CampaignFileError as e:
        knowledge_findings.append(
            {"rule": "knowledge/unreadable", "level": "error",
             "message": str(e), "source": knowledge.KNOWLEDGE_FILE})
        facts = []
    stale = [f for f in facts if f.get("stale")]
    for f in stale:
        items.append({"kind": "stale_fact", "week": None, "actor": None,
                      "title": f.get("text"),
                      "detail": "source changed since approval — reconcile",
                      "status": "needs_attention", "refs": []})
    pend_count = spine.count_pending(name)
    if pend_count:
        items.append({"kind": "pending_reviews", "week": None, "actor": None,
                      "title": f"{pend_count} pending review file(s) in the "
                               "Review tab",
                      "status": "needs_attention", "refs": []})

    def _sort_key(item):
        w = item.get("week")
        if _is_int_week(w):
            return (False, -w)
        return (True, 0)

    items.sort(key=_sort_key)
    # decisions BEFORE the cap (ticket 14): the briefing's slice cuts
    # week-None items — stale facts, pending reviews — last, so `items`
    # can silently drop every decision from readers that stop at the cap;
    # prep reads THIS key, and render_markdown keeps its honest "N more
    # not shown" line for its own capped view
    decisions = [i for i in items
                 if i.get("status") in ("pending", "needs_attention")]
    total = len(items)
    shown = items[:BRIEFING_CAP]
    doc = {
        "campaign": name,
        "since_week": since_week,
        "current_week": current_week,
        "focus": focus,
        "total": total,
        "shown": len(shown),
        "omitted": max(0, total - len(shown)),
        "items": shown,
        "decisions": decisions,
        "knowledge_findings": knowledge_findings,
    }
    # the quests section (tickets/06-quests-first-class.md): overdue
    # timers first, active quests intersecting the covered range, the
    # hooked count as one honest line. Deferred import: quests borrows the
    # raw-page byte contract from places.py, and places imports this
    # module — a top-level import here would make the triangle a cycle.
    # A vault page that does not parse degrades to a section error, the
    # same way _page_ref survives one — one bad hand-edit must not take
    # the whole briefing down.
    import quests as quest_store
    try:
        doc["quests"] = quest_store.briefing_section(
            name, since_week=since_week, current_week=current_week,
            today=today)
    except spine.CampaignFileError as e:
        doc["quests"] = {"overdue": [], "active": [], "hooks_not_shown": 0,
                         "counts": {}, "findings": [], "error": str(e)}
    doc["markdown"] = render_markdown(name, doc)
    return doc


def render_markdown(name: str, doc: dict) -> str:
    """Durable Markdown for the same items — the browser view and the
    on-disk/handout copy share one renderer so they cannot diverge."""
    lines = [f"# DM briefing — {name}",
             ""]
    if doc.get("current_week") is not None:
        lines.append(f"World clock: week {doc['current_week']}. "
                     f"Covering changes after week {doc.get('since_week')}.")
    if doc.get("focus"):
        lines.append(f"Focus: {', '.join(doc['focus'])}.")
    lines.append("")
    lines.append(f"{doc['total']} item(s)" +
                 (f" — showing {doc['shown']}, {doc['omitted']} more not "
                  "shown (raise the cap or narrow the range)" if doc["omitted"]
                  else ""))
    lines.append("")
    for item in doc["items"]:
        when = f" (week {item['week']})" if item.get("week") is not None else ""
        status = {"canon": "", "pending": " — PROPOSED, NOT CANON",
                  "needs_attention": " — NEEDS YOUR ATTENTION"}.get(
            item.get("status"), "")
        actor = f" [{item['actor']}]" if item.get("actor") else ""
        lines.append(f"- **{item.get('kind')}**{when}{actor}: "
                     f"{item.get('title')}{status}")
        for ref in item.get("refs") or []:
            lines.append(f"  - see {ref['type']}: `{ref['file']}` "
                         f"({ref['label']})")
    # error-level knowledge findings ride along like the quest findings
    # below: the section is where a GM would notice the read degrading
    for f in doc.get("knowledge_findings") or []:
        if (f or {}).get("level") == "error":
            lines.append(f"- ⚠ Knowledge finding — {f.get('message')} "
                         f"(`{f.get('source')}`)")
    _quests_markdown(doc, lines)
    if not doc["items"] and not _quests_present(doc) \
            and not any((f or {}).get("level") == "error"
                        for f in doc.get("knowledge_findings") or []):
        lines.append("_Nothing to report in this range._")
    return "\n".join(lines) + "\n"


def _quests_present(doc: dict) -> bool:
    q = doc.get("quests") or {}
    return bool(q.get("overdue") or q.get("active")
                or q.get("hooks_not_shown") or q.get("error")
                # error findings alone must still surface the section: a
                # bad page in a questless campaign is exactly when the
                # "your quests vanished" bug was invisible (ticket 09)
                or any((f or {}).get("level") == "error"
                       for f in q.get("findings") or []))


def _quests_markdown(doc: dict, lines: list) -> None:
    """The quests section of the briefing (quests.briefing_section): overdue
    timers FIRST — a timer the GM forgot is the one that kills the campaign
    — then the active quests touching the covered range, then the hooked
    count as one line. Rendered even when the week range has no items: an
    open timer does not care what week it is."""
    if not _quests_present(doc):
        return
    import quests as quest_store
    q = doc["quests"]
    lines.append("")
    lines.append("## Quests (open story)")
    if q.get("error"):
        lines.append(f"- _Quests could not be read: {q['error']}_")
        return
    # error-level findings ride along (a page that does not parse, an
    # unreadable quest page): the section is where a GM would notice the
    # read model degrading — warnings stay in the panel/CLI only
    for f in q.get("findings") or []:
        if (f or {}).get("level") == "error":
            lines.append(f"- ⚠ Quest finding — {f.get('message')} "
                         f"(`{f.get('source')}`)")
    for rec in q.get("overdue") or []:
        lines.append(f"- **OVERDUE** {rec['name']} (status {rec['status']},"
                     f" due {quest_store.due_label(rec)}) — "
                     f"`{rec['file']}`")
    for rec in q.get("active") or []:
        where = ", ".join(rec["places"]) if rec["places"] else \
            ", ".join(rec["factions"])
        patron = f", given by {rec['given_by']}" if rec["given_by"] else ""
        lines.append(f"- {rec['name']}{patron} — active"
                     + (f" at {where}" if where else "")
                     + f" — `{rec['file']}`")
    hooks = q.get("hooks_not_shown") or 0
    if hooks:
        lines.append(f"_{hooks} hook{'s' if hooks != 1 else ''} not "
                     "shown._")


# ---------------------------------------------------------------- disclosure


def _disclosure_path(name: str):
    return spine.campaign_dir(name) / DISCLOSURE_FILE


def load_disclosure(name: str) -> dict:
    doc = spine._safe_load(_disclosure_path(name))
    if not isinstance(doc, dict) or not isinstance(doc.get("revealed"), list):
        doc = {"schema_version": DISCLOSURE_SCHEMA, "revealed": []}
    return doc


def _save_disclosure(name: str, doc: dict) -> None:
    spine.write_text_atomic(_disclosure_path(name), spine.dump_yaml(doc))


def disclosure_after_image(store: dict, facts: list, entries: list) -> dict:
    """PURE document transform: return a NEW disclosure store with the
    given reveal entries appended. entries: {fact_id, week?} — each fact
    must exist, be current, and be PUBLIC in `facts` (the approved store's
    fact list): faction-restricted knowledge is not the party's just
    because the DM likes the idea. Duplicates of an already-revealed fact
    are dropped (revealing twice discloses nothing new). Raises ValueError
    naming the fact when a reveal is impossible — the caller decides
    whether that refuses a whole batch (session prepare) or one request
    (the reveal route)."""
    import copy
    by_id = {f.get("id"): f for f in (facts or []) if isinstance(f, dict)}
    out = copy.deepcopy(store or {"schema_version": DISCLOSURE_SCHEMA,
                                  "revealed": []})
    out.setdefault("revealed", [])
    have = {r.get("fact_id") for r in out["revealed"]}
    for entry in entries or []:
        fid = str((entry or {}).get("fact_id") or "")
        fact = by_id.get(fid)
        if fact is None:
            raise ValueError(f"no such fact: {fid}")
        if fact.get("visibility") != "public" or \
                fact.get("status") not in (None, "current"):
            raise ValueError(
                "only current public facts can be revealed to the party — "
                f"this fact is {fact.get('visibility')!r}/"
                f"{fact.get('status') or 'current'} ({fid})")
        if fid in have:
            continue  # already disclosed — idempotent
        out["revealed"].append({
            "fact_id": fid,
            "text": fact.get("text"),
            "revealed_week": entry.get("week"),
            "revealed": datetime.datetime.now(
                datetime.timezone.utc).isoformat(timespec="seconds"),
        })
        have.add(fid)
    return out


def reveal(name: str, fact_id: str, week: int | None = None) -> dict:
    """Move ONE current public fact into the party-disclosure record. Only
    `public` facts can be revealed — faction-restricted knowledge is not
    the party's just because the DM likes the idea (that's a deliberate
    second decision via a new fact). LOCK-ONLY canon writer (publication.py's
    tier 2): caller holds the campaign lock; this writes one file via the
    spine's atomic writer and the route git-snapshots."""
    doc = knowledge.load(name)
    facts = doc.get("facts", [])
    if not any(isinstance(f, dict) and f.get("id") == fact_id for f in facts):
        raise knowledge.KnowledgeNotFound(f"no such fact: {fact_id}")
    store = disclosure_after_image(
        load_disclosure(name), facts,
        [{"fact_id": fact_id, "week": week}])
    _save_disclosure(name, store)
    return store


def revoke(name: str, fact_id: str) -> dict:
    """LOCK-ONLY canon writer (publication.py's tier 2), like reveal."""
    store = load_disclosure(name)
    store["revealed"] = [r for r in store["revealed"]
                         if r.get("fact_id") != fact_id]
    _save_disclosure(name, store)
    return store


def handout_markdown(name: str) -> str:
    """The exportable party handout: ONLY the revealed facts' text. No
    mechanics, no faction-only knowledge, no pending proposals, no file
    paths or titles beyond what the revealed text itself says."""
    meta = spine.load_campaign_yaml(name)
    store = load_disclosure(name)
    lines = [f"# {meta.get('title') or name} — what the party knows", ""]
    if not store["revealed"]:
        lines.append("_Nothing has been disclosed to the party yet. Reveal "
                     "facts from the campaign's knowledge records to build "
                     "this handout._")
    for r in store["revealed"]:
        lines.append(f"- {r.get('text')}")
        if r.get("revealed_week") is not None:
            lines.append(f"  (known since week {r['revealed_week']})")
    lines.append("")
    lines.append("_DM note: this handout lists only deliberately disclosed "
                 "facts. It is safe to share on its own — sharing your "
                 "campaign folder is not._")
    return "\n".join(lines) + "\n"

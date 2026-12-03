"""Approved facts with faction-specific visibility (Phase 4).

Approval makes a fact canonical; it does NOT make that fact public. The
DM records facts here — each with stable id, approved text, optional
source file + revision, subjects, and an explicit visibility — and the
studio compiles the visible slice into state.yaml's `knowledge` section
for the engine (views.py reads it; the faction prompt embeds the view).

The record file is simulation/knowledge.yaml — separate in meaning from
editorial lore (lore/) and from the simulation state (state.yaml holds
only the COMPILED copy).

Visibility contract:
  - "dm_only"   never leaves this file (the default for unclassified
                lore-facts; no automatic mass publication, ever)
  - "public"    any faction may see it (public in the world — still not
                automatically what the PARTY has discovered; player
                disclosure is a separate, later step)
  - ["mint", …] only those faction ids see it

Staleness: a fact whose source file changed since approval keeps its
APPROVED text (the compiled state never silently picks up new wording);
the GET marks it stale and the DM re-approves after reconciling.

Supersession: a corrected fact supersedes the old one — the old record
stays (provenance), flips status to superseded, and stops compiling.
"""

import datetime
import uuid

import publication
import spine

KNOWLEDGE_FILE = "simulation/knowledge.yaml"
DISCLOSURE_FILE = "simulation/party-knowledge.yaml"
SCHEMA_VERSION = 1
VISIBILITIES = ("dm_only", "public")


class KnowledgeError(Exception):
    """Knowledge-store problem that maps to a 4xx response."""


class KnowledgeNotFound(KnowledgeError):
    """Unknown fact id — maps to 404."""


class KnowledgeConflict(KnowledgeError):
    """Conflicting state (e.g. editing or re-superseding a superseded fact)
    — maps to 409."""


def _path(name: str):
    return spine.campaign_dir(name) / KNOWLEDGE_FILE


def load(name: str) -> dict:
    """The full store doc ({schema_version, facts: []}); tolerant of
    absence and of hand-edits that emptied it."""
    doc = spine._safe_load(_path(name))
    if not isinstance(doc, dict):
        return {"schema_version": SCHEMA_VERSION, "facts": []}
    if not isinstance(doc.get("facts"), list):
        doc["facts"] = []
    return doc


def _save(name: str, doc: dict) -> None:
    spine.write_text_atomic(_path(name), spine.dump_yaml(doc))


def source_revision(name: str, fact: dict) -> str:
    """The CURRENT revision of the fact's source file, or ABSENT. An unsafe
    (traversal) path — possible in hand-edited canon written before
    validation existed — reads as ABSENT, never probed."""
    rel = str(fact.get("source_file") or "")
    if not rel:
        return publication.ABSENT
    try:
        target = publication._safe_target(spine.campaign_dir(name), rel)
    except (spine.CampaignNotFound, publication.PublicationError):
        return publication.ABSENT
    return publication.file_revision(target)


def with_staleness(name: str, doc: dict) -> list:
    """The facts list annotated with stale: true where the source file's
    current bytes no longer match the approved revision."""
    out = []
    for fact in doc.get("facts", []):
        fact = dict(fact)
        recorded = fact.get("source_revision")
        if fact.get("source_file") and recorded:
            fact["stale"] = source_revision(name, fact) != recorded
        else:
            fact["stale"] = False
        out.append(fact)
    return out


def _validate_visibility(visibility, faction_ids) -> str | list:
    if visibility in VISIBILITIES:
        return visibility
    if isinstance(visibility, list):
        unknown = [v for v in visibility if v not in faction_ids]
        if unknown:
            raise KnowledgeError(
                "visibility names unknown faction(s): " + ", ".join(unknown))
        if not visibility:
            raise KnowledgeError(
                "an empty visibility list is dm_only — say what you mean")
        return [str(v) for v in visibility]
    raise KnowledgeError(
        "visibility must be 'dm_only', 'public', or a list of faction ids")


def apply_fact_records(name: str, doc: dict, faction_ids: set,
                       records: list) -> tuple:
    """PURE document transform: apply fact records (upserts and supersedes)
    to a caller-owned store doc and return (doc, created_facts) — no load,
    no save, no publication; the caller compiles and publishes the result
    (the session_changes flow builds its after-images with this instead of
    calling several independent save functions).

    Each record: {text, visibility, subjects?, place_ids?, source_file?,
    week?, supersedes_fact_id?}. An unknown supersedes_fact_id raises
    KnowledgeNotFound; re-superseding an already-superseded fact raises
    KnowledgeConflict; superseding flips the old record to superseded on the
    SAME doc (one store write when the caller saves). created_facts maps
    the record's index to the new fact dict, so a caller can resolve
    references to facts the same batch creates."""
    created = {}
    for i, rec in enumerate(records or []):
        if not isinstance(rec, dict):
            raise KnowledgeError(f"fact record {i + 1}: not a mapping")
        old_id = rec.get("supersedes_fact_id")
        old = None
        if old_id:
            old = next((f for f in doc["facts"]
                        if f.get("id") == old_id), None)
            if old is None:
                raise KnowledgeNotFound(f"no such fact: {old_id}")
            if old.get("status") == "superseded":
                raise KnowledgeConflict(
                    f"fact {old_id} is already superseded")
        week = rec.get("week")
        if week is None and old is not None:
            week = old.get("week")
        if week is not None and (not isinstance(week, int)
                                 or isinstance(week, bool) or week < 1):
            # the same gate the route's FactBody applies (ticket 14): an
            # untyped record week from a future caller is a readable
            # error, not a TypeError on int(week) downstream
            raise KnowledgeError(
                f"fact record {i + 1}: week must be a campaign week "
                f"(an integer >= 1) or omitted, not {week!r}")
        explicit_src = str(rec.get("source_file") or "")
        inherited_src = (old.get("source_file") or "") if (
            not explicit_src and old is not None) else ""
        fact = _apply_upsert(name, doc, faction_ids,
                             text=rec.get("text"),
                             visibility=rec.get("visibility"),
                             subjects=rec.get("subjects"),
                             place_ids=rec.get("place_ids"),
                             source_file=explicit_src,
                             week=week)
        if inherited_src:
            _carry_source_file(name, fact, old)
        if old is not None:
            old["status"] = "superseded"
            old["superseded_by"] = fact["id"]
        created[i] = fact
    return doc, created


def _carry_source_file(name: str, fact: dict, old: dict) -> None:
    """Carry forward an old fact's source_file provenance on supersede when
    the caller did not specify a replacement source_file. If the source file
    still exists safely inside the campaign, approve against its current
    revision; otherwise preserve the recorded file/revision so staleness
    surfaces instead of crashing supersede."""
    old_src = str(old.get("source_file") or "")
    if not old_src:
        return
    try:
        target = publication._safe_target(spine.campaign_dir(name), old_src)
        rel = target.relative_to(
            spine.campaign_dir(name).resolve()).as_posix()
        rev = publication.file_revision(target)
    except (spine.CampaignNotFound, publication.PublicationError):
        rel = old_src
        rev = publication.ABSENT
    if rev != publication.ABSENT:
        fact["source_file"] = rel
        fact["source_revision"] = rev
        fact["stale"] = False
    else:
        fact["source_file"] = old_src
        if old.get("source_revision"):
            fact["source_revision"] = old["source_revision"]


def _apply_upsert(name: str, doc: dict, faction_ids: set, *, fact_id=None,
                  text, visibility, source_file: str = "", subjects=None,
                  source_revision: str | None = None,
                  week=None, place_ids=None) -> dict:
    """upsert's validation + mutation on a caller-owned (unsaved) doc.
    Shared by upsert (direct save) and the transactional record/supersede
    flows (the save rides the publication that also commits the compiled
    state)."""
    vis = _validate_visibility(visibility, faction_ids)
    text = str(text or "").strip()
    if not text:
        raise KnowledgeError("a fact needs text")
    if fact_id:
        fact = next((f for f in doc["facts"]
                     if f.get("id") == fact_id), None)
        if fact is None:
            raise KnowledgeNotFound(f"no such fact: {fact_id}")
        if fact.get("status") == "superseded":
            raise KnowledgeConflict(
                f"fact {fact_id} is superseded and cannot be edited — "
                "create a new fact or edit its replacement instead")
    else:
        fact = {"id": "fact-" + uuid.uuid4().hex[:8],
                "created": datetime.datetime.now(
                    datetime.timezone.utc).isoformat(timespec="seconds"),
                "status": "current"}
        doc["facts"].append(fact)
    fact["text"] = text
    fact["visibility"] = vis
    if week is not None:
        # provenance week (e.g. the chronicle week a rumor-fact came from);
        # display metadata only — the engine contract (compile_state_section)
        # never sees it
        fact["week"] = int(week)
    if subjects is not None:
        fact["subjects"] = [str(s) for s in subjects]
    if place_ids is not None:
        # the places this fact is ABOUT (the place-centered view):
        # structured join metadata alongside the free-text subjects. Ids are
        # not checked against a registry here — the store must work before
        # any place page exists; the place view reports unknown ids as
        # findings instead of dropping them.
        fact["place_ids"] = [str(p).strip() for p in place_ids
                             if str(p).strip()]
    if source_file:
        # the path rides a validated target: a '..' or absolute rel would
        # hash an arbitrary file outside the campaign (and re-hash it on
        # every GET — a stale/fresh oracle) and pin the traversal into canon
        try:
            target = publication._safe_target(spine.campaign_dir(name),
                                              str(source_file))
        except publication.PublicationError as e:
            raise KnowledgeError(str(e))
        rel = target.relative_to(
            spine.campaign_dir(name).resolve()).as_posix()
        rev = publication.file_revision(target)
        if rev == publication.ABSENT:
            raise KnowledgeError(f"no such source file: {rel}")
        fact["source_file"] = rel
        fact["source_revision"] = source_revision or rev
        fact["stale"] = False
    fact["approved"] = datetime.datetime.now(
        datetime.timezone.utc).isoformat(timespec="seconds")
    return fact


def upsert(name: str, *, fact_id: str | None = None, text: str,
           visibility, source_file: str = "", subjects=None,
           source_revision: str | None = None, week=None,
           place_ids=None) -> dict:
    """Create or update one fact, saving the store directly. Creating
    records the source file's CURRENT revision as approved (when a source
    file is given); updates that change text/visibility re-approve against
    the current revision too. Caller holds the campaign lock. (The studio's
    record/supersede routes use the transactional variants below — this
    direct save is the standalone path.)"""
    doc = load(name)
    state = spine.load_state(name)
    faction_ids = {f.get("id") for f in (state.get("factions") or [])}
    fact = _apply_upsert(name, doc, faction_ids, fact_id=fact_id, text=text,
                         visibility=visibility, source_file=source_file,
                         subjects=subjects, source_revision=source_revision,
                         week=week, place_ids=place_ids)
    _save(name, doc)
    return fact


def supersede(name: str, old_id: str, *, text: str, visibility,
              source_file: str = "", subjects=None, place_ids=None,
              week=None) -> dict:
    """Approve a corrected fact and flip the old one to superseded (kept
    for provenance, never compiled again). Direct-save variant; the
    studio's route uses supersede_fact_tx. place_ids/subjects/week/
    source_file omitted in the correction body carry forward from the old
    fact — a typo fix must not silently strip the fact's place
    associations, subjects, provenance week, or source file."""
    doc = load(name)
    old = next((f for f in doc["facts"] if f.get("id") == old_id), None)
    if old is None:
        raise KnowledgeNotFound(f"no such fact: {old_id}")
    if old.get("status") == "superseded":
        raise KnowledgeConflict(f"fact {old_id} is already superseded")
    subjects = old.get("subjects") if subjects is None else subjects
    place_ids = old.get("place_ids") if place_ids is None else place_ids
    week = old.get("week") if week is None else week
    state = spine.load_state(name)
    faction_ids = {f.get("id") for f in (state.get("factions") or [])}
    new = _apply_upsert(name, doc, faction_ids, text=text,
                        visibility=visibility, source_file=source_file,
                        subjects=subjects, place_ids=place_ids, week=week)
    if not source_file:
        _carry_source_file(name, new, old)
    # _apply_upsert mutated OUR doc — mark the old record on the same
    # object, one save, no lost-update window
    old["status"] = "superseded"
    old["superseded_by"] = new["id"]
    _save(name, doc)
    return new


def _input_base_revisions(name: str) -> dict:
    """The revisions of the files a transactional knowledge write reads/
    replaces, captured BEFORE the caller loads them: an external edit
    between load and publish then fails the base-revision check instead of
    being overwritten by the older in-memory copy."""
    d = spine.campaign_dir(name)
    return {
        KNOWLEDGE_FILE: publication.file_revision(_path(name)),
        "simulation/state.yaml": publication.file_revision(
            d / "simulation" / "state.yaml"),
        DISCLOSURE_FILE: publication.file_revision(d / DISCLOSURE_FILE),
    }


def _sync_disclosure(name: str, *, fact_id: str, action: str,
                     text: str | None = None) -> tuple:
    """Keep simulation/party-knowledge.yaml consistent when a revealed fact
    is superseded, downgraded away from 'public', or edited in place.
    Returns (updated_disclosure_doc_or_None, status_or_None)."""
    import briefing
    disc = briefing.load_disclosure(name)
    revealed = disc.get("revealed") or []
    if not any(r.get("fact_id") == fact_id for r in revealed):
        return None, None
    if action == "revoke":
        disc["revealed"] = [r for r in revealed if r.get("fact_id") != fact_id]
        return disc, "revoked"
    if action == "update":
        changed = False
        for r in revealed:
            if r.get("fact_id") == fact_id and r.get("text") != text:
                r["text"] = text
                changed = True
        return (disc, "updated") if changed else (None, None)
    return None, None


def record_fact_tx(name: str, *, fact_id: str | None = None, text: str,
                   visibility, source_file: str = "", subjects=None,
                   week=None, place_ids=None) -> tuple:
    """Record a fact AND compile the visible slice in ONE publication
    transaction: the store save, the compiled state commit, and (if a
    revealed fact was edited or downgraded away from public) the updated
    party-disclosure record ride the same publish. Caller holds the
    campaign lock. Returns (fact, publication result)."""
    base = _input_base_revisions(name)
    doc = load(name)
    state = spine.load_state(name)
    faction_ids = {f.get("id") for f in (state.get("factions") or [])}
    fact = _apply_upsert(name, doc, faction_ids, fact_id=fact_id, text=text,
                         visibility=visibility, source_file=source_file,
                         subjects=subjects, week=week, place_ids=place_ids)
    disc_doc, disc_status = (None, None)
    if fact_id:
        action = "update" if fact.get("visibility") == "public" else "revoke"
        disc_doc, disc_status = _sync_disclosure(
            name, fact_id=fact["id"], action=action, text=fact.get("text"))
    pub = _publish_store_and_state(
        name, doc, state, operation="record knowledge fact",
        base_revisions=base, disclosure_doc=disc_doc)
    if disc_status:
        pub["disclosure_sync"] = disc_status
    return fact, pub


def supersede_fact_tx(name: str, old_id: str, *, text: str, visibility,
                      source_file: str = "", subjects=None,
                      place_ids=None, week=None) -> tuple:
    """supersede + compile (+ revoke any stale disclosure of the retired
    fact) in one publication transaction (same reasoning as record_fact_tx).
    place_ids/subjects/week/source_file omitted in the correction body
    carry forward from the old fact (see supersede). Returns
    (new fact, publication result)."""
    base = _input_base_revisions(name)
    doc = load(name)
    old = next((f for f in doc["facts"] if f.get("id") == old_id), None)
    if old is None:
        raise KnowledgeNotFound(f"no such fact: {old_id}")
    if old.get("status") == "superseded":
        raise KnowledgeConflict(f"fact {old_id} is already superseded")
    subjects = old.get("subjects") if subjects is None else subjects
    place_ids = old.get("place_ids") if place_ids is None else place_ids
    week = old.get("week") if week is None else week
    state = spine.load_state(name)
    faction_ids = {f.get("id") for f in (state.get("factions") or [])}
    new = _apply_upsert(name, doc, faction_ids, text=text,
                        visibility=visibility, source_file=source_file,
                        subjects=subjects, place_ids=place_ids, week=week)
    if not source_file:
        _carry_source_file(name, new, old)
    old["status"] = "superseded"
    old["superseded_by"] = new["id"]
    disc_doc, disc_status = _sync_disclosure(
        name, fact_id=old_id, action="revoke")
    pub = _publish_store_and_state(
        name, doc, state, operation="supersede knowledge fact",
        base_revisions=base, disclosure_doc=disc_doc)
    if disc_status:
        pub["disclosure_sync"] = disc_status
    return new, pub


def _publish_store_and_state(name: str, doc: dict, state: dict,
                             operation: str,
                             base_revisions: dict | None = None,
                             disclosure_doc: dict | None = None) -> dict:
    """One transactional publish carrying BOTH the knowledge store and the
    state with the freshly compiled section (plus party-knowledge.yaml when
    an active disclosure was synced). base_revisions (the inputs' revisions,
    captured before the caller loaded them) make a concurrent external edit
    a 409 instead of a silent overwrite."""
    state = dict(state or {})
    state["knowledge"] = compile_state_section(name, doc=doc)
    writes = [
        {"path": KNOWLEDGE_FILE, "text": spine.dump_yaml(doc)},
        {"path": "simulation/state.yaml", "text": spine.dump_yaml(state)},
    ]
    if disclosure_doc is not None:
        writes.append(
            {"path": DISCLOSURE_FILE, "text": spine.dump_yaml(disclosure_doc)})
    result = publication.publish(name, writes, operation=operation,
                                 base_revisions=base_revisions)
    return result


def reconcile(name: str, fact_id: str) -> dict:
    """Re-approve a fact's source file after the DM has read the changed
    bytes: the recorded revision catches up. Approved text unchanged.
    LOCK-ONLY canon writer (publication.py's tier 2): the caller holds the
    campaign lock; one file, atomic write, route-level git snapshot."""
    doc = load(name)
    fact = next((f for f in doc["facts"] if f.get("id") == fact_id), None)
    if fact is None:
        raise KnowledgeNotFound(f"no such fact: {fact_id}")
    if not fact.get("source_file"):
        raise KnowledgeError("this fact has no source file")
    fact["source_revision"] = source_revision(name, fact)
    fact["approved"] = datetime.datetime.now(
        datetime.timezone.utc).isoformat(timespec="seconds")
    _save(name, doc)
    return fact


def compile_state_section(name: str, doc: dict | None = None) -> list:
    """The engine-side knowledge list: current, non-superseded facts only,
    compiled to the explicit contract views.py reads:
      {id, text, visibility: "public"|"restricted", known_to: [ids]}
    dm_only and superseded facts never reach the engine. `doc` skips the
    reload when the caller holds the store it just mutated."""
    doc = doc if doc is not None else load(name)
    out = []
    for fact in doc.get("facts", []):
        if fact.get("status") not in (None, "current"):
            continue
        vis = fact.get("visibility")
        if vis == "public":
            out.append({"id": fact.get("id"), "text": fact.get("text"),
                        "visibility": "public", "known_to": []})
        elif isinstance(vis, list) and vis:
            out.append({"id": fact.get("id"), "text": fact.get("text"),
                        "visibility": "restricted",
                        "known_to": [str(v) for v in vis]})
        # dm_only: omitted entirely
    return out

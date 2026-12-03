"""The link index over the campaign vault (obsidian-integration.md §2).

One pass over the campaign's markdown builds a resolver (name / alias /
filename -> page), a backlink index, and two advisory finding lists
(dangling links, name/alias collisions). Findings are findings, never
verdicts: they surface in the review queue and the doctor, nothing blocks.

What is in the graph: lore/entities/*.md pages, simulation/chronicle/*.md
(chronicles are resolvable targets — the Appearances pattern
[[0004-the-coffers-stay-shut|week 4]] must not dangle), and the maps'
companion notes (maps/cities|sites/*/<slug>.md — their `place:` links are
the map↔place join, so a place page's backlinks include its maps).
timeline.yaml stays OUT of the graph on purpose (§2, settled): the
chronicles carry the story-side links.

Frontmatter links count: Obsidian resolves [[...]] in YAML values too, so
the scanner runs over the raw page text, frontmatter included.
"""

import re
import threading
from pathlib import Path

import spine

# ![[embed]] and [[link]] resolve the same way; target = text before |,
# section anchors (#A#B, one or more) stripped, and the trailing backslash
# of the table-escaped form ([[Page\|alias]]) stripped. Obsidian also
# matches .md-suffixed targets ("[[House Ferrand.md]]"), so the suffix is
# stripped too. Embeds of ASSET files (![[scene.png]], ![[map.svg]]) are
# file references, not page links — skipped at resolution time UNLESS a
# page actually carries that name (a page may legitimately be
# "Vault.json.md"; found 2026-09-25).
_WIKI_LINK_RE = re.compile(
    r"!?\[\[([^\[\]#|]+)(?:#[^\[\]#|]*)*(?:\|[^\[\]]*)?\]\]")
_ASSET_TARGET_RE = re.compile(
    r"\.(png|jpe?g|gif|webp|avif|svg|uvtt|json|ya?ml|pdf|mp3|mp4|m4a|ogg|"
    r"wav|flac|webm|zip|bmp|tiff?|ico|heic|heif|txt|canvas|excalidraw)$",
    re.IGNORECASE)


def normalize_key(name: str) -> str:
    """The resolution key for a name/alias/filename — same normalization
    loregen applies to canon names (case, leading 'the', possessives)."""
    name = (name or "").strip().strip("'\"").removesuffix("'s").removesuffix("’s")
    low = name.lower()
    low = re.sub(r"^the\s+", "", low)
    return re.sub(r"\s+", " ", low).strip()


def _scan_text(text: str):
    """[(line_no, target)] for every wiki-link in a page of text. Code
    fences (``` / ~~~ blocks) and inline code spans are skipped — a code
    sample's [[Not A Page]] is not a link, and used to become a phantom
    dangling finding and a lore generation target. Asset-file targets are
    NOT decided here: whether one is a file reference or a real page
    (Vault.json.md) is only known once the resolver has had its say."""
    out = []
    in_fence = False
    for n, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        clean = re.sub(r"`[^`]*`", " ", line)
        for m in _WIKI_LINK_RE.finditer(clean):
            target = m.group(1).strip().rstrip("\\")
            if not target:
                continue
            if target.lower().endswith(".md"):
                target = target[:-3]
            if target:
                out.append((n, target))
    return out


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""  # an unreadable file is skipped, never a failed index


# The whole-vault index is rebuilt on every review GET, page view, and
# missing-pages check — the review queue is polled at ~1 s, and the parse
# cost is O(vault size), compounding as chronicles accumulate one file per
# week. The cache keys on a stat-only fingerprint (paths + mtime_ns + size
# of exactly the files build_index reads): rebuilds happen only when a
# scanned file actually changed, and the fingerprint walk never parses.
_CACHE_LOCK = threading.Lock()
_CACHE: dict = {}          # resolved campaign dir -> {"fp": tuple, "index": dict}
_CACHE_CAMPAIGNS = 8       # a studio tour of many campaigns must not pin every vault


def _fingerprint(campaign: Path) -> tuple:
    """(relpath, mtime_ns, size) for every file _build_index reads — kept
    in lockstep with its three scans (entities, chronicles, map companion
    notes). Stat only: no frontmatter parsing, no page reads."""
    out = []

    def add_dir(rel_dir: str) -> None:
        d = campaign / rel_dir
        if not d.is_dir():
            return
        for f in sorted(d.glob("*.md")):
            try:
                st = f.stat()
            except OSError:
                continue
            out.append((f.relative_to(campaign).as_posix(),
                        st.st_mtime_ns, st.st_size))

    def add_map_notes(rel_dir: str) -> None:
        base = campaign / rel_dir
        if not base.is_dir():
            return
        for slug_dir in sorted(base.iterdir()):
            note = slug_dir / f"{slug_dir.name}.md" if slug_dir.is_dir() else None
            if note is not None and note.is_file():
                try:
                    st = note.stat()
                except OSError:
                    continue
                out.append((note.relative_to(campaign).as_posix(),
                            st.st_mtime_ns, st.st_size))

    add_dir("lore/entities")
    add_dir("simulation/chronicle")
    add_map_notes("maps/cities")
    add_map_notes("maps/sites")
    return tuple(sorted(out))


def build_index(name: str) -> dict:
    """The vault index for one campaign, cached until the vault changes:

    pages      every entity page (spine.entity_pages shape) + chronicles,
               each with `kind` ("entity" | "chronicle") and `key`
    resolve    normalized key -> page dict (names, aliases, filename stems)
    backlinks  page file -> [{source_file, source_kind, source_name, line,
                              target}]
    dangling   [{file, line, target}] — targets resolving to nothing
    collisions [{key, files}] — one key claiming two pages

    The returned index is shared between callers until the vault changes:
    treat it as read-only (annotate copies, as lore.py's page view does).
    A page whose frontmatter does not parse raises CampaignFileError
    (readable 422 via the server handler) — same contract as the loaders;
    failures are never cached.
    """
    campaign = spine.require_campaign(name)
    fp = _fingerprint(campaign)
    key = str(campaign)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and hit["fp"] == fp:
            return hit["index"]
        index = _build_index(campaign)
        _CACHE[key] = {"fp": fp, "index": index}
        while len(_CACHE) > _CACHE_CAMPAIGNS:
            _CACHE.pop(next(iter(_CACHE)))
        return index


def _build_index(campaign: Path) -> dict:
    """The uncached index build (build_index holds the cache around it)."""
    # `source` is the index's discriminator (entity page vs chronicle); a
    # page's own freeform `kind` (banking house, place, district…) stays
    # untouched — it is the DM's data, not the index's. (The spine loaders
    # take the campaign NAME; the path's final segment is exactly that.)
    pages = [dict(p, source="entity") for p in spine.entity_pages(campaign.name)]

    chron_dir = campaign / "simulation" / "chronicle"
    chronicles = []
    if chron_dir.is_dir():
        for c in spine.chronicles(campaign.name):
            chronicles.append({
                "source": "chronicle",
                "kind": "",
                "name": c["title"],
                "file": c["file"],
                "aliases": [],
                "week": c["week"],
                "body": "",
                "note": "",
                "id": "",
            })
    pages.extend(chronicles)

    # companion notes: resolvable targets (vault-unique <slug>.md basenames)
    # and backlink sources — this is the map↔place join
    for map_kind in ("cities", "sites"):
        base = campaign / "maps" / map_kind
        if not base.is_dir():
            continue
        for slug_dir in sorted(base.iterdir()):
            if not slug_dir.is_dir():
                continue
            note = slug_dir / f"{slug_dir.name}.md"
            if note.is_file():
                pages.append({
                    "source": "map",
                    "kind": map_kind.rstrip("s"),
                    "name": slug_dir.name,
                    "file": f"maps/{map_kind}/{slug_dir.name}/{slug_dir.name}.md",
                    "aliases": [],
                    "body": "",
                    "note": "",
                    "id": "",
                })

    resolve: dict = {}
    claiming: dict = {}
    for p in pages:
        stem = Path(p["file"]).stem
        keys = [normalize_key(stem), normalize_key(p["name"])]
        keys += [normalize_key(a) for a in (p.get("aliases") or [])]
        keys = [k for k in dict.fromkeys(keys) if k]
        p["key"] = keys[0] if keys else ""
        for k in keys:
            if k in resolve and resolve[k]["file"] != p["file"]:
                # companion notes are pipeline-named after their slug (a city
                # map note always collides with the burg's entity page); the
                # DM cannot rename them, so ENTITY-vs-map collisions are
                # structural and never a finding — entity pages, scanned
                # first, win resolution (false positives found 2026-09-25).
                # Only that one direction is silenced: map-vs-map (a city
                # note and a site note sharing a slug) and map-vs-chronicle
                # are real ambiguities and stay findings.
                if {p["source"], resolve[k]["source"]} == {"map", "entity"}:
                    continue
                claiming.setdefault(k, {resolve[k]["file"]}).add(p["file"])
                continue  # first page wins resolution; the collision is a finding
            resolve.setdefault(k, p)

    backlinks: dict = {}
    dangling: list = []

    def scan(rel: str, kind: str, source_name: str) -> None:
        text = _read(campaign / rel)
        for n, target in _scan_text(text):
            page = resolve.get(normalize_key(target))
            if page is None and _ASSET_TARGET_RE.search(target):
                continue  # a file reference, not a page — but only when no
                # page carries the name (Vault.json.md beats [[Vault.json]])
            if page is not None:
                backlinks.setdefault(page["file"], []).append({
                    "source_file": rel,
                    "source_kind": kind,
                    "source_name": source_name,
                    "line": n,
                    "target": target,
                })
            else:
                dangling.append({"file": rel, "line": n, "target": target})

    for p in pages:
        if p["source"] in ("entity", "map"):
            scan(p["file"], p["source"], p["name"])
    for c in chronicles:
        scan(c["file"], "chronicle", c["name"])

    collisions = [{"key": k, "files": sorted(files)}
                  for k, files in sorted(claiming.items())]
    return {"pages": pages, "resolve": resolve, "backlinks": backlinks,
            "dangling": dangling, "collisions": collisions}


def backlinks_for(name: str, page_file: str, idx: dict | None = None) -> list:
    """The 'mentioned in' list for one page file, most interesting source
    first (chronicles before entities, then by file/line). Pass `idx` (a
    build_index result already in hand) to skip the rebuild."""
    return sorted(
        (idx or build_index(name))["backlinks"].get(page_file, []),
        key=lambda b: (0 if b["source_kind"] == "chronicle" else 1,
                       b["source_file"], b["line"]))


def findings(name: str) -> list:
    """Dangling links and collisions as review-queue findings (loregen's
    finding shape: file/line/rule/level/quote/note). Advisory by contract."""
    idx = build_index(name)
    out = []
    for d in idx["dangling"]:
        out.append({
            "file": d["file"], "line": d["line"], "rule": "links/dangling",
            "level": "warning", "quote": f"[[{d['target']}]]",
            "note": f"[[{d['target']}]] resolves to no entity page or "
                    "chronicle — create the page, or fix the link",
        })
    for c in idx["collisions"]:
        out.append({
            "file": c["files"][0], "line": 1, "rule": "links/collision",
            "level": "warning", "quote": c["key"],
            "note": f"name/alias '{c['key']}' is claimed by "
                    f"{len(c['files'])} pages ({', '.join(c['files'])}) — "
                    "links resolve to the first; rename or de-alias",
        })
    return out


def missing_page_targets(name: str) -> list:
    """Dangling wiki-links grouped by target, most-linked first — the
    fed-or-refused generation targets of vault stage 4 (every group has at
    least one source page: the link itself is the grounding)."""
    idx = build_index(name)
    groups: dict = {}
    for d in idx["dangling"]:
        key = normalize_key(d["target"])
        if not key:
            continue
        g = groups.setdefault(key, {"target": d["target"], "sources": set()})
        g["sources"].add(d["file"])
    out = [{"target": g["target"], "sources": sorted(g["sources"])}
           for g in groups.values()]
    out.sort(key=lambda t: (-len(t["sources"]), t["target"].lower()))
    return out


# ------------------------------------------------------- chronicle linkify

_SKIP_LINE_RE = re.compile(r"^\s*(#|\|)")
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_INLINE_CODE_RE = re.compile(r"(`+)(?!`).*?\1")


def _protected_spans(text: str) -> list[tuple[int, int]]:
    """Byte/char intervals where linkify_markdown must NEVER insert [[...]]:
    YAML frontmatter, fenced code blocks (including ```statblock), inline code
    spans, headings, and table rows."""
    spans: list[tuple[int, int]] = []
    pos = 0
    fm = _FRONTMATTER_RE.match(text)
    if fm:
        spans.append((0, fm.end()))
        pos = fm.end()

    lines = text[pos:].splitlines(keepends=True)
    in_fence_char = ""
    in_fence_len = 0
    fence_start = 0
    cur = pos
    for line in lines:
        nxt = cur + len(line)
        if in_fence_char:
            close_m = re.match(
                rf"^[ \t]*{re.escape(in_fence_char)}{{{in_fence_len},}}[ \t]*\r?\n?\Z",
                line)
            if close_m:
                spans.append((fence_start, nxt))
                in_fence_char = ""
                in_fence_len = 0
            cur = nxt
            continue
        open_m = _FENCE_OPEN_RE.match(line)
        if open_m:
            tok = open_m.group(1)
            in_fence_char = tok[0]
            in_fence_len = len(tok)
            fence_start = cur
            cur = nxt
            continue
        if _SKIP_LINE_RE.match(line):
            spans.append((cur, nxt))
        else:
            for cm in _INLINE_CODE_RE.finditer(line):
                spans.append((cur + cm.start(), cur + cm.end()))
        cur = nxt
    if in_fence_char:
        spans.append((fence_start, len(text)))
    return spans


def _in_protected(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    for a, b in spans:
        if start < b and end > a:
            return True
    return False


def linkify_markdown(text: str, entities) -> str:
    """Wrap the first occurrence of each known name/alias in a wiki-link
    (vault stage 4: chronicles linkified on write). Longest names first so
    "House Ferrand" wins over "Ferrand"; the matched text rides as the
    display, since the resolver normalizes case/articles/possessives.
    YAML frontmatter, fenced code blocks (including ```statblock), inline
    code spans, headings, and table rows are skipped, and text inside an
    existing [[link]] is never touched."""
    candidates = []
    for e in entities:
        for form in [str(e.get("name") or "")] + \
                [str(a) for a in (e.get("aliases") or [])]:
            form = form.strip()
            if len(form) >= 3 and not form.startswith("[["):
                candidates.append(form)
    candidates = sorted(set(candidates), key=len, reverse=True)
    if not candidates:
        return text

    spans = _protected_spans(text)
    for form in candidates:
        pattern = re.compile(
            r"\b" + re.escape(form).replace(r"\ ", r"\s+") + r"\b",
            re.IGNORECASE)
        for m in pattern.finditer(text):
            if _in_protected(spans, m.start(), m.end()):
                continue  # frontmatter, fence, inline code, heading, or table
            before = text[:m.start()]
            if before.count("[[") > before.count("]]"):
                break  # already linked once — one link per name per file
            text = text[:m.start()] + "[[" + m.group(0) + "]]" + text[m.end():]
            spans = _protected_spans(text)
            break
    return text


def linkify_chronicle(name: str, filename: str) -> bool:
    """Linkify one campaign chronicle in place (atomic write). True when
    the file changed. Names that resolve to nothing are left alone — the
    hallucination guard in reverse."""
    path = spine.campaign_dir(name) / "simulation" / "chronicle" / filename
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    linked = linkify_markdown(text, spine.load_entities(name))
    if linked == text:
        return False
    spine.write_text_atomic(path, linked)
    return True

"""Maps tab API: reads, city generation, world generation, world-map
rendering, battlemap site generation.

World generation (M1): POST /world wraps the documented headless-FMG
incantation exactly (docs/map-pipeline.md Tier 1) — a vitest run from the
FMG repo root with FMG_SEED/FMG_OUT env (plus FMG_OPTIONS when the DM
steers culture set / heightmap / climate / counts for THIS world; validated
here, deep-merged over the randomized options after randomize) — then
copies the raw dump into the campaign (D4) and runs `src/import_fmg.py` per
its real CLI (cwd=dnd-mapping; it drops candidate yamls under the
campaign-data scratch dir — its documented behavior), copying the produced
candidate yaml in as world/geography.yaml.
FMG headless exports no SVG, so the hero is rendered from the dump itself
by studio/worldmap.py (read-only; see that module for why regenerating is
not an option). POST /world-options is the read-only LLM pass that turns a
premise into suggested form values.

City generation: `node scripts/gen-city.mjs --world <campaign
world/source.*> --burg "<name|index>" --out <tmp>` with cwd=dnd-mapping
(D3: list-form args — the parent path contained `&` until 2026-10-04),
then copy outputs into the
campaign's maps/cities/<slug>/.

Site generation: the full documented battlemap chain — gen-<kind> → render
→ render-scene-png.mjs (sharp) → wrap — run in the engine home
(campaign-data/maps/sites/<name>, the battlemap CLI's documented output
location under the data root), then
the artifact set is copied into maps/sites/<slug>/ (D4).

Generation jobs are campaign MUTATIONS: each goes through the campaign's
FIFO job queue (routers/common.submit_campaign_job — 202 with a queue
position while another mutating job runs, ticket 02) and commits a canon
snapshot on success ("campaign/<name>: generate world / map city / map
site ..."). A map destination that already holds a DIFFERENT request (a
name or kind that slugifies onto the existing artifacts) refuses with
409 before anything is queued (ticket 64); the same request verbatim is
the documented regenerate-overwrite case.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import zlib
from datetime import datetime, timezone
from pathlib import Path

import canon
import engines
import links
import llm_client
import spine
import worldmap
import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from routers.common import (LLMBusy, require_campaign, run_llm_off_pool,
                            submit_campaign_job)

router = APIRouter()

# dnd-mapping's engine home is SHARED across campaigns and has no
# ENGINE_LOCK — per-campaign locks cannot see each other. This process-wide
# lock serializes staging: same-named sites would interleave artifacts
# (wrap globs *.uvtt) and a concurrent import would blur the candidates diff.
MAPPING_LOCK = threading.Lock()

_SEED_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SITE_KINDS = ("dungeon", "cave", "camp")
# characters a scene directory (engine home, Windows) cannot carry, plus
# the control-char class every spine validator carries (NUL breaks
# path.resolve; the rest never belongs in a name) — ticket 64
_BAD_SITE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MAP_LABEL_MAX = 120


class CityBody(BaseModel):
    burg: str
    place: str | None = None
    # optional explicit place id for the attachment metadata (place-centered-
    # campaign-view.md): lands in the companion note frontmatter and
    # params.yaml; the readable wiki-link stays the human-facing join
    place_id: str | None = None


class SiteBody(BaseModel):
    kind: str
    name: str
    seed: str | None = None
    place: str | None = None
    place_id: str | None = None


class WorldBody(BaseModel):
    seed: str
    force: bool = False
    options: dict | None = None


class WorldOptionsBody(BaseModel):
    premise: str


# The steering surface for headless worldgen (the Maps tab form and the
# world-options suggestion endpoint): every key overrides ONE randomized FMG
# option for THIS generation — anything not set still re-rolls with the
# seed, so steering is per world, never a house default.
# The enumerations mirror FMG at tag 1.153.1 (heightmap-templates.ts,
# cultures-generator.ts); the runner deep-merges them over the randomized
# options (FMG_OPTIONS env).
_CULTURE_SETS = ("world", "european", "oriental", "english", "antique",
                 "highFantasy", "darkFantasy", "random")
_HEIGHTMAP_TEMPLATES = ("volcano", "highIsland", "lowIsland", "continents",
                        "archipelago", "atoll", "mediterranean", "peninsula",
                        "pangea", "isthmus", "shattered", "taklamakan",
                        "oldWorld", "fractious")
# client key -> (low, high) for the integer counts, precipitation and the
# latitude band (FMG's north-south shift: ~10-25 sits the map in the frozen
# north like northern Europe, 50 straddles the equator, 70+ the far south)
_OPTION_RANGES = {
    "cultures": (1, 30),
    "states": (1, 60),
    "burgs": (50, 5000),
    "precipitation": (5, 500),
    "latitude": (0, 100),
}
_TEMPERATURE_KEYS = {"equator": "equator", "north_pole": "northPole",
                     "south_pole": "southPole"}


def _clean_world_options(raw):
    """Validate a client options dict; return the normalized client-format
    dict ({} when nothing is set). Raises ValueError naming the problem — a
    silently ignored override would generate a world the DM did not ask
    for. This is also the gate on the LLM suggestion endpoint: whatever it
    refuses never reaches the generator."""
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict):
        raise ValueError("options must be an object")
    allowed = ({"culture_set", "template", "temperature_c"}
               | set(_OPTION_RANGES))
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ValueError("unknown option(s): " + ", ".join(unknown)
                         + " — allowed: " + ", ".join(sorted(allowed)))
    out: dict = {}

    def as_int(key, v, low, high):
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise ValueError(f"{key} must be an integer {low}..{high}")
        return v

    cs = raw.get("culture_set")
    if cs not in (None, ""):
        if cs not in _CULTURE_SETS:
            raise ValueError("culture_set must be one of: "
                             + ", ".join(_CULTURE_SETS))
        out["culture_set"] = cs
    template = raw.get("template")
    if template not in (None, ""):
        if template not in _HEIGHTMAP_TEMPLATES:
            raise ValueError("template must be one of: "
                             + ", ".join(_HEIGHTMAP_TEMPLATES))
        out["template"] = template
    for key, (low, high) in _OPTION_RANGES.items():
        v = raw.get(key)
        if v is not None and v != "":
            out[key] = as_int(key, v, low, high)
    temps = raw.get("temperature_c")
    if temps not in (None, {}, ""):
        if not isinstance(temps, dict):
            raise ValueError("temperature_c must be an object")
        unknown_t = sorted(set(temps) - set(_TEMPERATURE_KEYS))
        if unknown_t:
            raise ValueError("unknown temperature_c key(s): "
                             + ", ".join(unknown_t)
                             + " — allowed: " + ", ".join(_TEMPERATURE_KEYS))
        picked = {}
        for key in _TEMPERATURE_KEYS:
            t = temps.get(key)
            if t is not None and t != "":
                picked[key] = as_int(f"temperature_c.{key}", t, -60, 60)
        if picked:
            out["temperature_c"] = picked
    return out


def _fmg_options_payload(client_options):
    """Client-format options -> the runner's FMG_OPTIONS JSON payload ({}
    when empty). The culture set exists in BOTH generation and map options
    and the generators read the map copy; the runner mirrors it down."""
    if not client_options:
        return {}
    gen: dict = {}
    mp: dict = {}
    if client_options.get("culture_set"):
        gen["cultures"] = {"set": client_options["culture_set"]}
    if client_options.get("template"):
        gen["template"] = client_options["template"]
    for key in ("cultures", "states", "burgs"):
        if client_options.get(key) is not None:
            gen.setdefault(key, {})["limit"] = client_options[key]
    if client_options.get("latitude") is not None:
        gen.setdefault("geography", {})["latitude"] = client_options["latitude"]
    climate: dict = {}
    if client_options.get("precipitation") is not None:
        climate["precipitation"] = client_options["precipitation"]
    if client_options.get("temperature_c"):
        climate["temperature"] = {
            _TEMPERATURE_KEYS[k]: v
            for k, v in client_options["temperature_c"].items()}
    if climate:
        mp["climate"] = climate
    out: dict = {}
    if gen:
        out["generation"] = gen
    if mp:
        out["map"] = mp
    return out


# ------------------------------------------------ ticket 60: the replay record
#
# The README's "everything regenerated from a recorded seed" had two
# unrecorded halves: the steering options survived only inside
# world/source.json, which a force regen overwrote in place, and the
# snapshot message named the seed but not the options — same seed +
# different steering = a different world, silently replacing the genesis
# record. The options now have their own replayable record beside the
# geography, and the old dump survives under world/genesis/.

def _recorded_world_options(d: Path) -> dict:
    """The steering record (world/options.yaml) -> the client-format dict;
    {} when absent or unreadable (pre-ticket-60 campaigns regenerate
    exactly as they always did)."""
    p = d / "world" / "options.yaml"
    if not p.is_file():
        return {}
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError):
        return {}
    opts = doc.get("options") if isinstance(doc, dict) else None
    return opts if isinstance(opts, dict) else {}


def _options_fingerprint(fmg_options: dict) -> str:
    """A stable short fingerprint of the RESOLVED steering payload: the
    snapshot message carries it beside the seed so two worlds with the
    same seed but different steering are never confused in the canon log
    (the payload, not the raw form, is what actually steered the run)."""
    canonical = json.dumps(fmg_options or {}, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]


def _fmg_version_of_record(name: str) -> str | None:
    """The FMG version that made the campaign's recorded world: import_fmg
    copies the dump's info.version into geography meta (the headless
    runner stamps it from the checkout at run time). None when no world or
    no recorded version — the caller treats None as unknown, never as a
    match."""
    meta = spine.load_geography(name).get("meta") or {}
    v = meta.get("fmg_version") if isinstance(meta, dict) else None
    v = str(v) if v else None
    return v.removesuffix("-headless") if v else None


# Premise -> options. The model picks values; _clean_world_options is the
# gate — whatever it refuses never reaches the generator.
_WORLD_OPTIONS_PROMPT = """You configure fantasy world-map generator options for a GM from a one-paragraph premise. Reply with ONLY a JSON object — no prose, no fences — using at most these keys (omit any you have no opinion on):

  culture_set   one of: world (mixed, no theme), european, oriental, english, antique (historic name pools), highFantasy, darkFantasy (race-themed cultures whose homelands follow their nature: dwarven cultures settle mountains and hills, giant cultures the coldest bands, elven cultures forests), random
  template      heightmap: one of volcano, highIsland, lowIsland, continents, archipelago, atoll, mediterranean, peninsula, pangea, isthmus, shattered, taklamakan, oldWorld, fractious
  cultures      culture count, integer 1-30. The highFantasy set holds 17 cultures and darkFantasy 18 — a count AT OR ABOVE the set size guarantees every race in the set appears; lower counts drop races at random. For a dwarves-and-trolls world pick highFantasy with cultures 17.
  states        nation count, integer 1-60
  burgs         settlement count, integer 50-5000
  temperature_c object with up to: equator, north_pole, south_pole — integer degrees C each, -60..60 (defaults 27 / -30 / -15; a lower north_pole makes a brutal frozen north)
  latitude      where the map sits on the globe, integer 0-100: low values put it in the frozen north (like northern Europe), 50 straddles the equator, high values the far south. An "icy north" world wants a low latitude AND a low north_pole temperature.
  precipitation integer 5-500 (default 100)

Example: premise "a frozen north held by dwarves and trolls, warmer southern kingdoms" -> {"culture_set":"highFantasy","template":"continents","latitude":15,"temperature_c":{"north_pole":-45}}

Premise: """


def _extract_json_object(text):
    """The outermost JSON object in a model reply (fences tolerated)."""
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the model's reply")
    return json.loads(text[start:end + 1])


@router.post("/api/campaign/{name}/world-options")
async def post_world_options(name: str, body: WorldOptionsBody):
    """Premise -> suggested worldgen options (one LLM pass; read-only —
    this fills the form, it generates nothing). The completion runs on the
    dedicated bounded LLM pool (routers.common.run_llm_off_pool, ticket
    97): a minutes-long provider call must not occupy a default worker
    thread and stall the quick routes behind it — a full pool is a 503,
    never a silent wait."""
    require_campaign(name)
    premise = (body.premise or "").strip()
    if not premise:
        raise HTTPException(status_code=422,
                            detail="premise must be a non-empty description")
    if len(premise) > 2000:
        raise HTTPException(status_code=422,
                            detail="premise must be under 2000 characters")

    def suggest():
        # whole callable on the LLM pool thread: begin_run resets the
        # thread-local ceiling on the same thread that meters the pass
        # below (ticket 76's reset, ticket 97's thread)
        llm_client.begin_run()
        return _extract_json_object(llm_client.complete(
            _WORLD_OPTIONS_PROMPT + premise, temperature=0.2, max_tokens=512))

    try:
        raw = await run_llm_off_pool(suggest)
    except LLMBusy as e:  # the dedicated pool is full — refuse, not queue
        raise HTTPException(status_code=503, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:  # JSONDecodeError subclasses ValueError
        raise HTTPException(status_code=502,
                            detail=f"unusable suggestion: {e}")
    try:
        options = _clean_world_options(raw)
    except ValueError as e:
        raise HTTPException(
            status_code=502,
            detail=f"the model suggested an invalid option ({e}) — fill the "
                   "form manually")
    return {"options": options, "premise": premise}


def _place_link(raw: str | None) -> str | None:
    """The attach-to-place form value -> a wiki-link target, or None when
    empty. Stripped; anything else is the DM's display name verbatim."""
    place = (raw or "").strip()
    return place or None


def _stub_place_page(name: str, place: str, log) -> None:
    """Create the place's entity page as a stub when nothing resolves it —
    mechanical metadata (the link target must exist in Obsidian), not
    generated prose. Create-only; whatever exists is never clobbered."""
    try:
        known = {links.normalize_key(p["name"]) for p in spine.entity_pages(name)}
    except spine.CampaignFileError:
        return
    if links.normalize_key(place) in known:
        return
    try:
        spine.write_entity_page(
            name, place,
            {"kind": "place", "name": place},
            "(Stub page — created when this place was mapped. Add lore "
            "here, or in Obsidian.)")
        log(f"stubbed place page: lore/entities/{place}.md")
    except (spine.CampaignError, OSError) as e:
        log(f"place stub skipped: {e}")


def _companion_note(dest: Path, slug: str, front: dict, body: str) -> Path:
    """The map's companion note (vault §4): generated with the artifact —
    embed by vault-unique basename, frontmatter links, params summary.
    Regenerated on re-map, like params.yaml; hand edits do not survive."""
    meta = yaml.safe_dump(
        {k: v for k, v in front.items() if v not in (None, "", [], {})},
        sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
    text = (f"---\n{meta}\n---\n\n{body.strip()}\n" if meta
            else f"{body.strip()}\n")
    path = dest / f"{slug}.md"
    # atomic like every canon write (ticket 64): a crash mid-write must not
    # leave a truncated note for the next snapshot to commit under an
    # unrelated message
    spine.write_text_atomic(path, text)
    return path


# ------------------------------------------------ ticket 64: slug collisions
#
# Two distinct names that slugify identically ("Drowned Crypt" vs "drowned
# crypt") share one maps/<kind>/<slug>/ destination — the second job used
# to silently replace the first's artifacts. The review batch refuses the
# same class with a 409 (_claim_page_target); the map jobs now do too,
# keyed on a DIFFERING request: re-submitting the same request verbatim is
# the existing regenerate-overwrite case (the companion note and
# params.yaml say regeneration replaces; hand edits do not survive) and
# passes with no --force.

def _note_frontmatter(dest: Path, slug: str) -> dict | None:
    """A companion note's frontmatter, or None when absent or unreadable —
    read-only, best effort (a broken hand edit must never 500 the guard)."""
    try:
        text = (dest / f"{slug}.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if not text.startswith("---"):
        return None
    try:
        doc = yaml.safe_load(text.split("---", 2)[1])
    except yaml.YAMLError:
        return None
    return doc if isinstance(doc, dict) else None


def _recorded_map_identity(dest: Path, slug: str) -> tuple[str | None,
                                                           str | None]:
    """What an existing maps/<kind>/<slug>/ destination says it holds:
    (name, kind) from params.yaml — engine-written for cities, studio-
    written for sites — falling back to the companion note's frontmatter
    (which carries `burg` for cities, `name` for sites). (None, None) when
    nothing readable is there: a crashed job's leftover or a hand-made
    folder."""
    name = kind = None
    try:
        p = dest / "params.yaml"
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) \
            if p.is_file() else None
    except (yaml.YAMLError, OSError, UnicodeDecodeError):
        doc = None
    if isinstance(doc, dict):
        if isinstance(doc.get("name"), str) and doc["name"].strip():
            name = doc["name"].strip()
        if isinstance(doc.get("kind"), str) and doc["kind"].strip():
            kind = doc["kind"].strip()
    if name is None:
        front = _note_frontmatter(dest, slug)
        if front:
            v = front.get("name") or front.get("burg")
            if isinstance(v, str) and v.strip():
                name = v.strip()
    return name, kind


def _refuse_map_collision(dest: Path, slug: str, wanted_name: str,
                          wanted_kind: str | None, kind_dir: str) -> None:
    """409 at submit time when the destination exists and THIS request
    differs from what it already holds (the ruling the ticket took: refuse
    on a differing request, no version suffix, no --force). The name
    compares verbatim — 'Drowned Crypt' and 'drowned crypt' are two names
    for one folder, exactly the pair the ticket names. The kind compares
    only when both sides know it (cities pass None; a site re-generated as
    a different kind is a different request into the same artifacts)."""
    if not dest.is_dir():
        return
    have_name, have_kind = _recorded_map_identity(dest, slug)
    if have_name == wanted_name and (have_kind is None or wanted_kind is None
                                     or have_kind == wanted_kind):
        return  # the same request again — regeneration, not a collision
    if have_name is None:
        detail = (f"maps/{kind_dir}/{slug}/ already exists but its "
                  "artifacts record no readable name (a leftover from a "
                  "crashed job, or a hand-made folder) — generating "
                  f"{wanted_name!r} there would silently replace them. "
                  "Remove or rename the existing folder first; nothing "
                  "was queued.")
    elif have_name == wanted_name:
        detail = (f"maps/{kind_dir}/{slug}/ already holds a "
                  f"{have_kind or 'different-kind'} named {have_name!r} — "
                  f"this job would generate a {wanted_kind} into the same "
                  "folder and silently replace it. Remove or rename the "
                  "existing folder first; nothing was queued.")
    else:
        detail = (f"maps/{kind_dir}/{slug}/ already holds {have_name!r} — "
                  f"{wanted_name!r} slugifies to the same destination, and "
                  "generating it would silently replace the existing "
                  "artifacts. Rename one of the two (or remove the "
                  "existing folder to regenerate it); nothing was queued.")
    raise HTTPException(status_code=409, detail=detail)


def ensure_site_slugs(name: str):
    """One-time mechanical rename (vault §4, load-bearing): site directories
    used to carry identical basenames (scene.png, scene.svg, scene.json) —
    Obsidian resolves embeds by filename, so every artifact becomes
    <slug>.<ext> (cities already work this way). Idempotent, non-blocking
    (skipped while a job holds the lock), never raises; snapshots a real
    rename. params.yaml keeps its name — nobody embeds it."""
    try:
        d = spine.require_campaign(name)
    except spine.CampaignError:
        return None
    sites = d / "maps" / "sites"
    if not sites.is_dir():
        return None
    renames = []
    for site in sorted(sites.iterdir()):
        if not site.is_dir():
            continue
        for ext in ("png", "svg", "json"):
            old, new = site / f"scene.{ext}", site / f"{site.name}.{ext}"
            if old.is_file() and not new.exists():
                renames.append((old, new))
    if not renames:
        return None
    lock = spine.campaign_lock(name)
    if not lock.acquire(blocking=False):
        return None
    done = 0
    try:
        for old, new in renames:
            try:
                old.rename(new)
                done += 1
            except OSError:
                pass  # vanished mid-list (concurrent rename) — never a 500
        if done:
            canon.snapshot(name, f"campaign/{name}: slug site artifact basenames "
                                 f"({done} file(s) renamed for vault-unique embeds)")
    finally:
        lock.release()
    return done


@router.get("/api/campaign/{name}/maps")
def get_maps(name: str):
    d = require_campaign(name)
    ensure_site_slugs(name)  # lazy legacy scene.* -> <slug>.*, no-op when done
    return {
        "cities": [_entry(d, "cities", slug) for slug in spine.map_slugs(name, "cities")],
        "sites": [_entry(d, "sites", slug) for slug in spine.map_slugs(name, "sites")],
    }


def _entry(d: Path, kind: str, slug: str) -> dict:
    base = d / "maps" / kind / slug
    svg = _first(base, "*.svg")
    geojson = _first(base, "*.geojson")
    params = _first(base, "params.yaml")
    label = slug
    if params is not None:
        try:
            doc = yaml.safe_load(params.read_text(encoding="utf-8")) or {}
        except (yaml.YAMLError, OSError):
            doc = {}  # a corrupt hand-edited params.yaml must not 500 the list
        if isinstance(doc, dict):
            label = doc.get("name") or doc.get("label") or slug
    return {
        "slug": slug,
        "label": label,
        "svg": _file_url(svg),
        "params": _file_url(params),
        "geojson": _file_url(geojson),
    }


def _first(base: Path, pattern: str):
    if not base.is_dir():
        return None
    for p in sorted(base.glob(pattern)):
        return p
    return None


def _file_url(path):
    if path is None:
        return None
    return f"/campaign-file/{path.relative_to(spine.campaigns_root()).as_posix()}"


@router.post("/api/campaign/{name}/maps/cities", status_code=202)
def post_city(name: str, body: CityBody):
    d = require_campaign(name)
    burg = (body.burg or "").strip()
    if not burg:
        raise HTTPException(status_code=422,
                            detail="burg must be a non-empty name or burg id")
    if burg.startswith("-") or len(burg) > _MAP_LABEL_MAX \
            or any(ord(ch) < 32 for ch in burg):
        raise HTTPException(
            status_code=422,
            detail=f"invalid burg {burg!r} — must not start with '-' or "
                   f"exceed {_MAP_LABEL_MAX} characters")
    if not spine.slugify(burg):
        raise HTTPException(
            status_code=422,
            detail=f"burg {burg!r} has no usable slug — name it with letters or digits")
    source = spine.world_source(name)
    if source is None:
        raise HTTPException(
            status_code=422,
            detail="campaign has no world/source.* — generate a world first "
                   "(Maps tab); a city map is generated from the world dump "
                   "or not at all (fed-or-refused)")

    # gen-city resolves --burg by name OR dump index; the Maps tab submits
    # the index because generated worlds can hold two same-named burgs in
    # different nations (seed 6161: two Stormbergs — ticket 41). Everything
    # derived down here (the place default, the companion-note provenance)
    # speaks NAMES, so resolve an id submission through geography.yaml —
    # the same import the picker listed, so its ids are the dump's.
    burg_name = burg
    if burg.isdigit():
        settlements = spine.load_geography(name).get("major_settlements") or []
        names = [s.get("name") for s in settlements
                 if isinstance(s, dict) and str(s.get("burg_id")) == burg
                 and s.get("name")]
        if len(names) != 1:
            raise HTTPException(
                status_code=422,
                detail=f"burg id {burg} does not resolve to exactly one "
                       "settlement in world/geography.yaml — pick the burg "
                       "from the Maps-tab list, or pass its name")
        burg_name = names[0]

    place = _place_link(body.place) or burg_name  # cities default to their burg
    try:
        spine.entity_page_filename(place)  # nameable before the job runs
    except spine.CampaignError as e:
        raise HTTPException(status_code=422, detail=str(e))

    # ticket 64: the destination is the generated file's stem — normally
    # the burg name's slug — so a second city whose name slugifies
    # identically would land on the first's artifacts. Refuse a differing
    # request for the expected destination; the job re-checks with the
    # REAL stem below.
    expected_slug = spine.slugify(burg_name)
    _refuse_map_collision(d / "maps" / "cities" / expected_slug,
                          expected_slug, burg_name, None, "cities")

    def job(log):
        out = Path(tempfile.mkdtemp(prefix="studio-city-"))
        try:
            log(f"generating {burg_name} from {source.name} via gen-city.mjs"
                + (f" (burg id {burg})" if burg_name != burg else ""))
            rc, lines = engines.run_node(
                engines.DND_MAPPING, "scripts/gen-city.mjs",
                "--world", str(source), "--burg", burg, "--out", str(out),
                on_line=log, timeout=600)
            if rc != 0:
                raise RuntimeError("gen-city.mjs failed (rc=%s): %s"
                                   % (rc, engines.tail_detail(lines)))
            outputs = [p for p in sorted(out.iterdir()) if p.is_file()]
            if not outputs:
                raise RuntimeError("gen-city.mjs produced no output files")
            svg = next((p for p in outputs if p.suffix == ".svg"), None)
            if svg is None:
                raise RuntimeError("no .svg in gen-city output")
            # the slug is the GENERATED FILE's stem, never the raw form
            # value: `--burg 12` writes natabashe.svg, and a directory or
            # ![[embed]] named after "12" would reference nothing
            slug = spine.slugify(svg.stem)
            dest = d / "maps" / "cities" / slug
            # ticket 64: re-check with the REAL stem — the submit guard ran
            # on the expected slug, but a job queued ahead (or an engine
            # stem that differs) must still not silently replace a
            # different city's artifacts. Same city again = regeneration,
            # the documented overwrite.
            if dest.is_dir():
                have, _ = _recorded_map_identity(dest, slug)
                if have != burg_name:
                    raise RuntimeError(
                        f"maps/cities/{slug}/ already holds "
                        f"{have or 'an unreadable artifact set'} — refusing "
                        f"to replace it with {burg_name!r}; remove or "
                        "rename the existing folder")
            for p in outputs:
                engines.copy_file(p, dest / p.name)
                log(f"copied {p.name} -> maps/cities/{slug}/")
            _stub_place_page(name, place, log)
            note = _companion_note(
                dest, slug,
                {"kind": "city map", "place": f"[[{place}]]",
                 "place_id": (body.place_id or "").strip() or None,
                 "burg": burg_name},
                f"![[{slug}.svg]]\n\nCity map of {place}, generated from the "
                f"world dump ({source.name}) via settlemaker.")
            log(f"companion note: maps/cities/{slug}/{note.name}")
            canon.snapshot(name, f"campaign/{name}: map city {slug}")
            return {"slug": slug,
                    "svg": f"/campaign-file/{name}/maps/cities/{slug}/{svg.name}"}
        finally:
            shutil.rmtree(out, ignore_errors=True)

    return submit_campaign_job("map-city", name, job)


# --------------------------------------------------------------- world gen


@router.post("/api/campaign/{name}/world", status_code=202)
def post_world(name: str, body: WorldBody):
    """seed → headless FMG → import → copy into the workspace (M1)."""
    d = require_campaign(name)
    seed = (body.seed or "").strip()
    if not _SEED_RE.match(seed):
        raise HTTPException(
            status_code=422,
            detail="seed must be 1-64 characters of [A-Za-z0-9_-] "
                   "(it becomes FMG_SEED and a filename)")
    if (d / "world" / "geography.yaml").is_file() and not body.force:
        raise HTTPException(
            status_code=409,
            detail="world/geography.yaml already exists — pass force:true to "
                   "regenerate (this replaces world/source.* and "
                   "world/geography.yaml)")
    try:
        cleaned_options = _clean_world_options(body.options)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    # ticket 60: a forced regeneration promises to reproduce the recorded
    # world — that promise holds only when the live FMG checkout is still
    # the version that made it (same seed + different FMG = a different
    # world, silently). Refuse before anything runs when both sides are
    # known and differ; either side unknown (pre-ticket-60 campaigns, no
    # clone, no git) degrades to a pass — never a false refusal — and a
    # missing clone fails loudly in the engine run itself.
    if body.force and (d / "world" / "geography.yaml").is_file():
        recorded = _fmg_version_of_record(name)
        live = engines.fmg_checkout_version()
        if recorded and live and live.removesuffix("-headless") != recorded:
            raise HTTPException(
                status_code=409,
                detail=f"the recorded world was generated with FMG "
                       f"{recorded} but the checkout is at {live} — the "
                       "same seed would silently regenerate a DIFFERENT "
                       "world. Repin the checkout (git -C dnd-mapping/"
                       "tools/Fantasy-Map-Generator checkout "
                       f"{recorded}, or python setup-tools.py) or move "
                       "world/ aside to start a fresh genesis record")

    def job(log):
        # ticket 24 R1: the create-versus-replace gate above ran at SUBMIT
        # time — a world-gen queued ahead of this one may have written
        # geography.yaml since (exactly the race the FIFO cannot see).
        # Re-check under the campaign lock this job runs in, the same
        # pattern as the week job's find_pending re-check: a create-only
        # job that finds a world on disk refuses with the route's own
        # message — nothing was run or spent. force skips it, as it skips
        # the route's gate: a forced job still replaces.
        if (d / "world" / "geography.yaml").is_file() and not body.force:
            log("refusing: a world already exists — it landed while this "
                "job was queued; force:true is required to replace it")
            raise RuntimeError(
                "world/geography.yaml already exists — pass force:true to "
                "regenerate (this replaces world/source.* and "
                "world/geography.yaml) — a world landed while this job was "
                "queued; nothing was run or spent")
        tmp = Path(tempfile.mkdtemp(prefix="studio-world-"))
        try:
            fmg = engines.fmg_dir()
            # ticket 60: replay the record. A forced regen with no explicit
            # options reuses the steering the recorded world was generated
            # with (the Maps tab omits options entirely when the form is
            # empty): same seed + same options + same FMG version = the
            # same world. Explicit options — {} included — re-steer
            # deliberately and become the new record.
            client_options = cleaned_options
            if body.options is None:
                recorded_opts = _recorded_world_options(d)
                if recorded_opts:
                    try:
                        client_options = _clean_world_options(recorded_opts)
                    except ValueError:
                        # it validated when it was recorded; a validator
                        # that has since tightened must not brick regen
                        log("recorded options no longer validate — "
                            "regenerating unsteered: "
                            + json.dumps(recorded_opts, sort_keys=True))
                        client_options = {}
                    else:
                        log("replaying recorded options: "
                            + json.dumps(recorded_opts, sort_keys=True))
            fmg_options = _fmg_options_payload(client_options)
            env = {"FMG_SEED": seed, "FMG_OUT": str(tmp)}
            if fmg_options:
                env["FMG_OPTIONS"] = json.dumps(fmg_options)
                log(f"steering: FMG_OPTIONS={env['FMG_OPTIONS']}")
            live_version = engines.fmg_checkout_version(fmg)
            log(f"headless FMG seed {seed} (FMG_SEED={seed} vitest run"
                + (f", checkout at {live_version})" if live_version else ")"))
            rc, lines = engines.run_node(
                fmg, "node_modules/vitest/vitest.mjs", "run",
                "src/generators/headless-export.test.ts",
                timeout=900, on_line=log, env=env)
            if rc != 0:
                raise RuntimeError("headless FMG failed (rc=%s): %s"
                                   % (rc, engines.tail_detail(lines)))
            dump = tmp / f"headless-{seed}.json"
            if not dump.is_file():
                raise RuntimeError(
                    f"FMG ran but wrote no {dump.name} — check FMG_OUT handling")

            world = d / "world"
            world.mkdir(parents=True, exist_ok=True)
            source = world / "source.json"
            # ticket 60: the genesis record survives a force regen. The
            # dump is the only full record of the world's resolved options
            # and it used to be overwritten in place — the old one now
            # lands under world/genesis/, never a source.* sibling
            # (spine.world_source globs source.* and must keep resolving
            # to the LIVE dump).
            if source.is_file():
                try:
                    old = json.loads(source.read_text(encoding="utf-8"))
                    old_seed = str((old.get("info") or {}).get("seed")
                                   or "noseed")
                except (OSError, ValueError):
                    old_seed = "noseed"
                genesis_dir = world / "genesis"
                genesis_dir.mkdir(parents=True, exist_ok=True)
                old_slug = spine.slugify(old_seed) or "noseed"
                aside = genesis_dir / f"source-{old_slug}.json"
                n = 2
                while aside.exists():  # a same-seed regen keeps every record
                    aside = genesis_dir / f"source-{old_slug}-{n}.json"
                    n += 1
                engines.copy_file(source, aside)
                log(f"genesis record preserved -> world/genesis/{aside.name}")
            engines.copy_file(dump, source)
            # Remove any stale world/source.map (or other source.* sibling)
            # so spine.world_source() resolves unambiguously to source.json.
            for other_src in world.glob("source.*"):
                if other_src.name != source.name and other_src.is_file():
                    try:
                        other_src.unlink()
                    except OSError:
                        pass
            log("genesis record copied -> world/source.json")

            candidates = engines.candidate_drop_dir()
            with MAPPING_LOCK:  # the scratch drop dir is the shared engine home
                before = ({p.name for p in candidates.glob("*.yaml")}
                          if candidates.is_dir() else set())
                log("importing geography via src/import_fmg.py")
                rc, lines = engines.run_py(
                    engines.DND_MAPPING, "src/import_fmg.py", str(dump),
                    timeout=300, on_line=log)
                if rc != 0:
                    raise RuntimeError("import_fmg.py failed (rc=%s): %s"
                                       % (rc, engines.tail_detail(lines)))
                produced = None
                for ln in lines:  # the summary line: "<dump> -> <out>.yaml: ..."
                    m = re.search(r"-> (\S+\.yaml):", ln)
                    if m:
                        produced = m.group(1)
                        break
                if produced is None:  # fall back to a candidates-dir diff
                    new = ({p.name for p in candidates.glob("*.yaml")} - before) \
                        if candidates.is_dir() else set()
                    produced = sorted(new)[0] if new else None
                cand = candidates / produced if produced else None
                if not cand or not cand.is_file():
                    raise RuntimeError(
                        "import_fmg.py wrote no candidate yaml — cannot stage "
                        "world/geography.yaml")
                engines.copy_file(cand, world / "geography.yaml")
            log(f"candidate {cand.name} copied -> world/geography.yaml")

            geo = yaml.safe_load(
                (world / "geography.yaml").read_text(encoding="utf-8")) or {}
            summary = geo.get("summary") or {}

            # hero: FMG headless exports no svg; render from the dump
            # (studio/worldmap.py — pure read, no regeneration)
            map_url = None
            try:
                info = worldmap.render_world_map(source, world / "map.svg")
                map_url = f"/campaign-file/{name}/world/map.svg"
                log(f"rendered world/map.svg ({info.get('mode')})")
            except Exception as e:  # best effort — the world exists regardless
                log(f"world/map.svg skipped: {e}")

            # ticket 60: the replayable steering record beside the
            # geography (source.json preserves the raw dump; options.yaml
            # is the client-format record the next regen replays), and the
            # fingerprint of what actually steered this run into the canon
            # message — the seed alone never distinguished two differently
            # steered worlds.
            fingerprint = _options_fingerprint(fmg_options)
            # the replayable steering record is canon too — atomic (ticket 64)
            spine.write_text_atomic(world / "options.yaml", yaml.safe_dump(
                {"seed": seed, "options": client_options or {}},
                sort_keys=False, allow_unicode=True))
            log(f"options recorded -> world/options.yaml "
                f"(fingerprint {fingerprint})")

            canon.snapshot(name, f"campaign/{name}: generate world "
                                 f"(seed {seed}, options {fingerprint})")
            return {"nations": int(summary.get("nations") or 0),
                    "settlements": int(summary.get("settlements") or 0),
                    "map": map_url}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    return submit_campaign_job("world-gen", name, job)


@router.post("/api/campaign/{name}/maps/world-map", status_code=202)
def post_world_map(name: str):
    """Render world/map.svg from the EXISTING world/source.* — read-only;
    geography is never regenerated (studio/worldmap.py docstring explains
    why re-running the generator is not an option)."""
    d = require_campaign(name)
    source = spine.world_source(name)
    if source is None:
        raise HTTPException(
            status_code=422,
            detail="campaign has no world/source.* — generate a world first "
                   "(Maps tab); the world map renders from the genesis "
                   "record or not at all (fed-or-refused)")

    def job(log):
        live_source = spine.world_source(name)
        if live_source is None:
            raise RuntimeError(
                "campaign has no world/source.* — generate a world first")
        out = d / "world" / "map.svg"
        log(f"rendering world/map.svg from {live_source.name} "
            "(read-only: geography is not regenerated)")
        info = worldmap.render_world_map(live_source, out)
        log(f"mode: {info['mode']}")
        canon.snapshot(name, f"campaign/{name}: render world map")
        return {"svg": f"/campaign-file/{name}/world/map.svg",
                "mode": info["mode"]}

    # world-map writes world/map.svg, which a force world-gen also replaces —
    # it takes the same per-campaign mutation lock as every other writer
    return submit_campaign_job("world-map", name, job)


# ---------------------------------------------------------- battlemap sites


@router.post("/api/campaign/{name}/maps/sites", status_code=202)
def post_site(name: str, body: SiteBody):
    """battlemap.py gen-<kind> → render → rasterize (sharp) → wrap UVTT."""
    d = require_campaign(name)
    kind = (body.kind or "").strip().lower()
    if kind not in _SITE_KINDS:
        raise HTTPException(
            status_code=422,
            detail="kind must be one of dungeon|cave|camp")
    site_name = (body.name or "").strip()
    if not site_name:
        raise HTTPException(status_code=422,
                            detail="name must be a non-empty site name")
    if site_name.startswith("-") or len(site_name) > _MAP_LABEL_MAX:
        raise HTTPException(
            status_code=422,
            detail=f"site name must not start with '-' or exceed "
                   f"{_MAP_LABEL_MAX} characters")
    if _BAD_SITE_NAME.search(site_name):
        raise HTTPException(
            status_code=422,
            detail='name must not contain any of <>:"/\\|?* '
                   "(or control characters)")
    hostile = spine.windows_hostile_stem(site_name)
    if hostile:
        raise HTTPException(status_code=422, detail=hostile)
    if not spine.slugify(site_name):
        raise HTTPException(
            status_code=422,
            detail=f"site {site_name!r} has no usable slug — name it with letters or digits")
    raw_seed = (body.seed or "").strip()
    if raw_seed:
        if not _SEED_RE.fullmatch(raw_seed):
            raise HTTPException(
                status_code=422,
                detail="seed must be 1-64 characters of letters, digits, "
                       "underscores, or hyphens (and must not start with '-')")
        seed = raw_seed
    else:
        seed = str(
            zlib.crc32(spine.slugify(site_name).encode("utf-8")) % 10_000_000)
    slug = spine.slugify(site_name)
    # ticket 64: 'Drowned Crypt' vs 'drowned crypt' slugify to one
    # maps/sites/<slug>/ — the second job used to replace the first's
    # artifacts silently. Refuse a differing request (name or kind); the
    # same request verbatim is the documented regenerate case.
    _refuse_map_collision(d / "maps" / "sites" / slug, slug, site_name,
                          kind, "sites")
    place = _place_link(body.place)
    if place:
        try:
            spine.entity_page_filename(place)  # nameable before the job runs
        except spine.CampaignError as e:
            raise HTTPException(status_code=422, detail=str(e))

    def job(log):
        # Re-check collision INSIDE the campaign lock so two queued jobs
        # targeting the same slug with different names/kinds cannot overwrite
        # each other (ticket 82).
        dest = d / "maps" / "sites" / slug
        if dest.is_dir():
            have_label, have_kind = _recorded_map_identity(dest, slug)
            if have_label != site_name or have_kind != kind:
                raise RuntimeError(
                    f"maps/sites/{slug}/ already holds "
                    f"{have_label or 'an unreadable artifact set'} "
                    f"({have_kind or 'unknown kind'}) — refusing to replace "
                    f"it with {site_name!r} ({kind})")
        root = engines.DND_MAPPING
        # the battlemap engine home is under the campaign-data root; the
        # subprocesses get CAMPAIGN_DATA_ROOT from engines._run, and --dir /
        # the rasterizer arg are passed dnd-mapping-relative (the chain's
        # documented argv shape — render-scene-png.mjs joins its arg onto
        # the dnd-mapping root)
        engine_dir = engines.map_sites_dir() / site_name
        try:
            rel = os.path.relpath(engine_dir, root)
        except ValueError:
            # repo and campaign-data root on different Windows drives (CI's
            # checkout on D: with tmp on C: caught this; a real install can
            # do it too): no relative form exists, and the chain resolves
            # --dir by joining onto the mapping root — an absolute path
            # replaces the base on both platforms, so pass it through
            rel = str(engine_dir)
        with MAPPING_LOCK:
            # Clear stale artifacts in engine_dir (e.g., leftover *.uvtt)
            # before running the pipeline.
            if engine_dir.exists():
                shutil.rmtree(engine_dir, ignore_errors=True)

            def stage(label, call, what):
                log(label)
                rc, lines = call()
                if rc != 0:
                    raise RuntimeError(f"{what} failed (rc={rc}): "
                                       + engines.tail_detail(lines))
                return lines

            stage(f"battlemap.py gen-{kind} --seed {seed} --name \"{site_name}\"",
                  lambda: engines.run_py(root, "src/battlemap.py", f"gen-{kind}",
                                         "--seed", seed, "--name", site_name,
                                         timeout=300, on_line=log),
                  f"battlemap.py gen-{kind}")
            stage(f"battlemap.py render --dir {rel}",
                  lambda: engines.run_py(root, "src/battlemap.py", "render",
                                         "--dir", rel, timeout=300, on_line=log),
                  "battlemap.py render")
            log(f"render-scene-png.mjs {rel} (sharp)")
            rc, png_lines = engines.run_node(
                root, "scripts/render-scene-png.mjs", rel, timeout=300, on_line=log)
            if rc != 0:
                joined_png = " ".join(png_lines)
                if "sharp" in joined_png or "Cannot find module" in joined_png:
                    raise RuntimeError(
                        "scene rasterization failed — sharp is unavailable "
                        "(the tool tree is broken or half-installed). "
                        "Documented repair: run `npm install "
                        "--no-audit --no-fund` in dnd-mapping/tools/"
                        "settlemaker (or python studio/doctor.py --fix), "
                        "then try again")
                raise RuntimeError(f"render-scene-png.mjs failed (rc={rc}): "
                                   + engines.tail_detail(png_lines))
            stage(f"battlemap.py wrap --dir {rel}",
                  lambda: engines.run_py(root, "src/battlemap.py", "wrap",
                                         "--dir", rel, timeout=300, on_line=log),
                  "battlemap.py wrap")

            scene = engine_dir / "scene.json"
            svg = engine_dir / "scene.svg"
            png = engine_dir / "scene.png"
            uvtt = next(iter(sorted(engine_dir.glob("*.uvtt"))), None)
            missing = [p.name for p in (scene, svg, png) if not p.is_file()]
            if uvtt is None or not uvtt.is_file():
                # wrap writes <slug>.uvtt from the scene name (which the
                # route passed as the site name) — name the concrete file
                # it failed to produce, like scene/svg/png above
                missing.append(f"{slug}.uvtt")
            if missing:
                raise RuntimeError(
                    "scene pipeline did not produce: " + ", ".join(missing))

            # vault-unique basenames (§4): <slug>.png/.svg/.json — embeds
            # resolve by filename, and every site used to collide on scene.*
            # (the UVTT already ships as <slug>.uvtt)
            for p in (scene, svg, png):
                engines.copy_file(p, dest / f"{slug}{p.suffix}")
                log(f"copied {p.name} -> maps/sites/{slug}/")
            engines.copy_file(uvtt, dest / uvtt.name)
            log(f"copied {uvtt.name} -> maps/sites/{slug}/")
        if place:
            _stub_place_page(name, place, log)
        # provenance beside the artifact set, as cities do — atomic like
        # every canon write (ticket 64)
        spine.write_text_atomic(dest / "params.yaml", yaml.safe_dump(
            {"name": site_name, "kind": kind, "seed": seed,
             "generator": f"battlemap.py gen-{kind} + render + rasterize + wrap",
             "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
             "place_id": (body.place_id or "").strip() or None},
            sort_keys=False, allow_unicode=True))

        note = _companion_note(
            dest, slug,
            {"kind": f"{kind} battlemap", "place": f"[[{place}]]" if place else None,
             "place_id": (body.place_id or "").strip() or None,
             "name": site_name, "seed": seed},
            f"![[{slug}.png]]\n\n{site_name} — a {kind} scene (seed {seed}). "
            f"The {uvtt.name} beside this note drops straight into Foundry "
            "(walls, doors and lights live).")
        log(f"companion note: maps/sites/{slug}/{note.name}")

        base = f"/campaign-file/{name}/maps/sites/{slug}/"
        canon.snapshot(name, f"campaign/{name}: map site {slug}")
        return {"slug": slug, "label": site_name,
                "svg": base + f"{slug}.svg", "png": base + f"{slug}.png",
                "uvtt": base + uvtt.name, "scene": base + f"{slug}.json"}

    return submit_campaign_job("map-site", name, job)

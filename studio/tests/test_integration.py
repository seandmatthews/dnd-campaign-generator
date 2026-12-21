"""Integration tier: the real engine CLIs, invoked with the routers' argv.

The fast suite monkeypatches studio/engines.py, so it proves route
semantics but never notices an engine's CLI or output format drifting.
These tests run the actual subprocesses behind the wrappers and pin the
seams the studio depends on — one test per engine entry point:

  routers/simulation.py -> agentic-simulator  src/why.py, src/views.py,
                              src/tick.py
  routers/maps.py       -> dnd-mapping       scripts/gen-city.mjs,
                              src/import_fmg.py, src/battlemap.py
                              gen/render + scripts/render-scene-png.mjs
                              + wrap, FMG headless-export.test.ts
  studio/loregen.py     -> verification      check.py

Ground rules (D3): subprocess list args only (the parent path contained
`&` until 2026-10-04), `-X utf8` for python, explicit timeouts, assertions on
exit codes and bytes — never an LLM, never the network. Nothing touches the
repo's real campaign-data/ (ticket 91): the session data_root fixture builds
a throwaway root under pytest's tmp from files git carries — the ruravaqan
state is agentic-simulator's tracked test fixture, the sample world is the
tracked Bouieland pair (worlds/raw/candidate-5-full.json, the pinned test
dump, + its curated geography worlds/candidates/bouieland-1204.yaml, same
seed 137451204) — and every subprocess gets the studio's one engine-locating
variable, CAMPAIGN_DATA_ROOT (engines._run), pointed at it. Within the root
the tier behaves exactly as the routers do: the engine home is documented
scratch (D4) — state is copied in as simulation.py does, the generated
battlemap site is mirrored into a tmp dir and its scratch copy removed, and
import_fmg.py's candidate yaml is left where the engine writes it (that is
its documented behavior).
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

PARENT = Path(__file__).resolve().parents[2]  # repo root
DND_MAPPING = PARENT / "dnd-mapping"
AGENTIC_SIMULATOR = PARENT / "agentic-simulator"
VERIFICATION = PARENT / "verification"
FMG = DND_MAPPING / "tools" / "Fantasy-Map-Generator"
REPO_DATA_ROOT = PARENT / "campaign-data"  # the real data home (ticket 35)

PY = [sys.executable, "-X", "utf8"]  # mirrors engines.run_py

# What this tier needs that git does not carry — the same two tool paths
# run-tests.py's INTEGRATION_NEEDS checks (tools/ is gitignored; everything
# else is built from tracked files by the data_root fixture, ticket 91).
# pytest.ini documents `pytest -m integration` as a direct invocation; this
# guard makes a fresh clone skip cleanly the way the orchestrator's note
# does, instead of erroring through the fixtures.
NEEDS = [
    DND_MAPPING / "tools" / "Fantasy-Map-Generator",
    DND_MAPPING / "tools" / "settlemaker" / "dist" / "index.js",
]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not all(p.exists() for p in NEEDS),
        reason="missing (gitignored) prerequisites: dnd-mapping/tools — "
               "run setup-tools.py; see run-tests.py"),
]

# The throwaway data root the session fixture installs; None until it runs.
# A module global (not a closure) so studio/tests' fast-tier pin can call
# engine_env() directly and assert on the merge.
DATA_ROOT = None

# The tracked files the throwaway root is built from (ticket 91). The world
# pair is seed-matched: bouieland-1204.yaml is candidate-5-full.json's own
# curated geography (seed 137451204), so the burg names gen-city resolves
# are the dump's.
TRACKED_STATE = (AGENTIC_SIMULATOR / "tests" / "fixtures"
                 / "ruravaqan-state.yaml")
TRACKED_WORLD_DUMP = DND_MAPPING / "worlds" / "raw" / "candidate-5-full.json"
TRACKED_GEOGRAPHY = (DND_MAPPING / "worlds" / "candidates"
                     / "bouieland-1204.yaml")


def engine_env(env=None, data_root=None):
    """The environment the studio hands its engines (engines._run): one
    variable, CAMPAIGN_DATA_ROOT, locates the engine home, chronicle, replay
    dir, battlemap sites and import scratch — pointed at the throwaway data
    root, never the repo's real campaign-data/. The caller's env (FMG_SEED,
    a test override) merges over it, exactly as _run's does."""
    root = data_root if data_root is not None else DATA_ROOT
    if root is None:
        raise RuntimeError("no data root: the data_root fixture has not run")
    merged = {"CAMPAIGN_DATA_ROOT": str(root)}
    if env:
        merged.update({k: str(v) for k, v in env.items()})
    return {**os.environ, **merged}


def run(cmd, cwd, timeout, env=None):
    """List-form args (the parent path contained `&` until 2026-10-04),
    captured, hard cap."""
    return subprocess.run(
        [str(c) for c in cmd], cwd=str(cwd), env=engine_env(env),
        timeout=timeout,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace")


@pytest.fixture(scope="session", autouse=True)
def data_root(tmp_path_factory):
    """The throwaway campaign-data root (ticket 91), built once from files
    git carries: the ruravaqan state as campaigns/ruravaqan/simulation/
    state.yaml (canon, the copy-in source) and the sample world as
    campaigns/sample/world/{source.json,geography.yaml} (the layout the
    maps router reads). Autouse: EVERY subprocess this module launches is
    pointed here via engine_env(), so nothing runs against the repo's real
    campaign-data/ even in tests that never name this fixture."""
    global DATA_ROOT
    root = tmp_path_factory.mktemp("integration-data")
    sample = root / "campaigns" / "sample" / "world"
    sample.mkdir(parents=True)
    shutil.copy2(TRACKED_WORLD_DUMP, sample / "source.json")
    shutil.copy2(TRACKED_GEOGRAPHY, sample / "geography.yaml")
    state = root / "campaigns" / "ruravaqan" / "simulation" / "state.yaml"
    state.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(TRACKED_STATE, state)
    DATA_ROOT = root
    yield root
    DATA_ROOT = None


def sample_world(data_root):
    """The sample campaign's world dir in the throwaway root."""
    return data_root / "campaigns" / "sample" / "world"


def ruravaqan_state(data_root):
    """The ruravaqan campaign's canon state in the throwaway root."""
    return (data_root / "campaigns" / "ruravaqan"
            / "simulation" / "state.yaml")


@pytest.fixture(scope="module")
def engine_state(data_root):
    """The routers' copy-in (D4, simulation.py copy_state_in): campaign
    state -> engine home, previous engine state kept as state.yaml.bak.
    The engine reads a fixed engine-home state.yaml; the campaign is canon."""
    dst = data_root / "engine-home" / "state.yaml"
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file():
        shutil.copy2(dst, dst.parent / "state.yaml.bak")
    shutil.copy2(ruravaqan_state(data_root), dst)
    return dst


# ------------------------------------------- routers/simulation.py seams ----

def test_why_json_seam(data_root):
    """POST /simulation/why runs, verbatim (simulation.py post_why):
    python -X utf8 src/why.py <week> <faction> --json --state <campaign
    state>   (cwd=agentic-simulator)"""
    r = run([*PY, "src/why.py", "4", "mint", "--json",
             "--state", ruravaqan_state(data_root)],
            cwd=AGENTIC_SIMULATOR, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    data = json.loads(r.stdout)  # the router json.loads stdout
    assert data["week"] == 4
    assert data["faction"] == "mint"
    assert isinstance(data["lines"], list) and data["lines"]
    assert all(isinstance(line, str) for line in data["lines"])


def test_why_human_mode_seam(data_root):
    """The same command WITHOUT --json must stay human format: rc 0 and
    output that is not JSON (--json must be an addition, not a replacement:
    the router's 404 path greps the human 'no recorded event' line)."""
    r = run([*PY, "src/why.py", "4", "mint",
             "--state", ruravaqan_state(data_root)],
            cwd=AGENTIC_SIMULATOR, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip()
    with pytest.raises(ValueError):
        json.loads(r.stdout)


def test_views_seam(data_root):
    """GET /simulation/views/{id} runs, verbatim (simulation.py get_view):
    python -X utf8 src/views.py <faction_id> --state <campaign state>
    (cwd=agentic-simulator)"""
    r = run([*PY, "src/views.py", "mint",
             "--state", ruravaqan_state(data_root)],
            cwd=AGENTIC_SIMULATOR, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    view = yaml.safe_load(r.stdout)  # the router yaml.safe_loads stdout
    assert isinstance(view, dict)
    assert view["you"]["id"] == "mint"
    assert "week" in view


def test_tick_inspect_is_read_only_seam(engine_state):
    """tick.py with NO args: rc 0, prints the city (the inspect mode the
    scheduler builds on), and the engine home's state.yaml is byte-for-byte
    untouched — the read-only proof. (The canon advance is tick.py --live,
    which spends LLM credits and is NOT exercised here.)"""
    before = engine_state.stat().st_mtime_ns
    r = run([*PY, "src/tick.py"], cwd=AGENTIC_SIMULATOR, timeout=180)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Ruravaqan" in r.stdout
    assert engine_state.stat().st_mtime_ns == before


# ------------------------------------------- studio/loregen.py seam ---------

def test_check_structural_seam(tmp_path):
    """loregen._structural_findings runs, verbatim:
    python -X utf8 check.py <file> --out <dir>   (cwd=verification)
    Deliberately awful prose must come back as a findings.json queue."""
    prose = tmp_path / "awful.md"
    prose.write_text(
        "The customs men dragged the harbor dispute through every quarter of "
        "the city for what felt like a season and a half while the tanneries "
        "fumed and the bells rang and nobody with coin to lose could sleep "
        "for the sound of the picketers outside their shuttered warehouses.\n"
        "\n"
        "It was an ancient evil, as everyone eventually agreed. House Ferrand "
        "laid the blame on the Ruravaquan estate and its many debts.\n",
        encoding="utf-8")
    out = tmp_path / "findings"
    r = run([*PY, "check.py", prose, "--out", out],
            cwd=VERIFICATION, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    findings_file = out / "findings.json"
    assert findings_file.is_file(), r.stdout
    findings = json.loads(findings_file.read_text(encoding="utf-8"))
    assert isinstance(findings, list) and findings
    assert all("rule" in f for f in findings)
    rules = {f["rule"] for f in findings}
    assert "structural/long-sentence" in rules   # the 45-word opener
    assert "structural/canon-variant" in rules   # Ruravaquan ~ canon Ruravaqan


# ------------------------------------------- routers/maps.py seams ----------

def _port_burg(data_root) -> str:
    """One burg by name from the sample geography.yaml with port: true."""
    geo = yaml.safe_load(
        (sample_world(data_root) / "geography.yaml").read_text(
            encoding="utf-8")) or {}
    for s in geo.get("major_settlements") or []:
        if s.get("port"):
            return str(s["name"])
    pytest.skip("sample geography.yaml lists no port burg")


def test_gen_city_seam(tmp_path, data_root):
    """POST /maps/cities runs, verbatim (maps.py city job):
    node scripts/gen-city.mjs --world <campaign source.json> --burg <name>
        --out <tmp>   (cwd=dnd-mapping)"""
    out = tmp_path / "city"
    r = run(["node", "scripts/gen-city.mjs",
             "--world", sample_world(data_root) / "source.json",
             "--burg", _port_burg(data_root), "--out", out],
            cwd=DND_MAPPING, timeout=120)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    svgs = list(out.glob("*.svg"))
    assert svgs and svgs[0].stat().st_size > 100_000  # a real city, not a stub
    assert list(out.glob("*.geojson")), sorted(p.name for p in out.iterdir())
    params = (out / "params.yaml").read_text(encoding="utf-8")
    assert "harbour" in params  # harbourSize recorded — port burgs need piers


def test_import_fmg_seam(data_root):
    """POST /world step 2 runs, verbatim (maps.py world job):
    python -X utf8 src/import_fmg.py <dump.json>   (cwd=dnd-mapping)
    The summary line must carry '<dump> -> <name>.yaml:' — that regex is how
    the router finds the candidate it stages as world/geography.yaml. The
    candidate yaml is left in the data root's scratch dir (documented
    scratch, ticket 35)."""
    r = run([*PY, "src/import_fmg.py",
             sample_world(data_root) / "source.json"],
            cwd=DND_MAPPING, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    m = re.search(r"-> (\S+\.yaml):", r.stdout)  # the router's own regex
    assert m, r.stdout
    assert (data_root / "scratch" / "map-candidates"
            / m.group(1)).is_file()


# ------------------------------------ CAMPAIGN_DATA_ROOT override (ticket 35)


def test_env_override_engine_reads_tmp_home(tmp_path, data_root):
    """The engine CLI resolves its home from $CAMPAIGN_DATA_ROOT: state
    copied into <tmp>/engine-home is what tick.py's inspect mode reads —
    proven by a faction name that exists nowhere else."""
    home = tmp_path / "engine-home"
    home.mkdir(parents=True)
    state = yaml.safe_load(
        ruravaqan_state(data_root).read_text(encoding="utf-8"))
    state["factions"][0]["name"] = "Envproof Wardens"
    (home / "state.yaml").write_text(yaml.safe_dump(state), encoding="utf-8")
    r = run([*PY, "src/tick.py"], cwd=AGENTIC_SIMULATOR, timeout=120,
            env={"CAMPAIGN_DATA_ROOT": str(tmp_path)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Envproof Wardens" in r.stdout, \
        "tick read a state other than <CAMPAIGN_DATA_ROOT>/engine-home"


def test_env_override_battlemap_writes_only_under_tmp(tmp_path):
    """The battlemap CLI resolves its sites home from $CAMPAIGN_DATA_ROOT:
    gen-cave writes <tmp>/maps/sites/<name>/ and nothing under the repo's
    data root or the engine tree."""
    site = "envproof-cave"
    r = run([*PY, "src/battlemap.py", "gen-cave", "--seed", "5",
             "--name", site],
            cwd=DND_MAPPING, timeout=120,
            env={"CAMPAIGN_DATA_ROOT": str(tmp_path)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "maps" / "sites" / site / "scene.json").is_file()
    assert not (REPO_DATA_ROOT / "maps" / "sites" / site).exists()
    assert not (DND_MAPPING / "worlds" / "sites" / site).exists()


def test_env_override_import_fmg_drops_under_tmp(tmp_path, data_root):
    """The importer's candidate drop dir follows $CAMPAIGN_DATA_ROOT —
    nothing lands in the repo's scratch, and the tracked candidates dir is
    untouched. The pin on the tracked dir is "no file appears or changes",
    not a name check: the tier's own fixture world IS a tracked candidate
    (bouieland-1204.yaml), legitimately (ticket 91)."""
    tracked = DND_MAPPING / "worlds" / "candidates"
    before = {p.name: p.read_text(encoding="utf-8")
              for p in tracked.glob("*.yaml")}
    r = run([*PY, "src/import_fmg.py",
             sample_world(data_root) / "source.json"],
            cwd=DND_MAPPING, timeout=120,
            env={"CAMPAIGN_DATA_ROOT": str(tmp_path)})
    assert r.returncode == 0, r.stdout + r.stderr
    m = re.search(r"-> (\S+\.yaml):", r.stdout)
    assert m, r.stdout
    assert (tmp_path / "scratch" / "map-candidates" / m.group(1)).is_file()
    assert not (REPO_DATA_ROOT / "scratch" / "map-candidates"
                / m.group(1)).exists()
    after = {p.name: p.read_text(encoding="utf-8")
             for p in tracked.glob("*.yaml")}
    assert after == before


def test_battlemap_chain_seam(tmp_path, data_root):
    """POST /maps/sites: the full documented chain with exactly the argv
    maps.py passes (battlemap.py's --dir paths are dnd-mapping-relative,
    and the rasterizer resolves its arg against the dnd-mapping root too —
    so the chain runs in the engine home under the data root (ticket 35),
    per maps.py's own docstring, and the artifact set is mirrored into
    tmp). If sharp is broken this fails loudly — that is the point; the
    documented repair is plain npm install in tools/settlemaker."""
    site = "smoke-cave"
    engine_dir = data_root / "maps" / "sites" / site
    try:  # maps.py's rel-path + cross-drive fallback (no relative form)
        rel = os.path.relpath(engine_dir, DND_MAPPING)
    except ValueError:
        rel = str(engine_dir)

    def battlemap(*args):
        return run([*PY, "src/battlemap.py", *args], cwd=DND_MAPPING,
                   timeout=180)

    try:
        r = battlemap("gen-cave", "--seed", "7", "--name", site)
        assert r.returncode == 0, r.stdout + r.stderr
        r = battlemap("render", "--dir", rel)
        assert r.returncode == 0, r.stdout + r.stderr
        r = run(["node", "scripts/render-scene-png.mjs", rel],
                cwd=DND_MAPPING, timeout=180)
        assert r.returncode == 0, (
            "scene rasterization failed (sharp) — documented repair: "
            "npm install in dnd-mapping/tools/settlemaker: "
            + r.stdout + r.stderr)
        r = battlemap("wrap", "--dir", rel)
        assert r.returncode == 0, r.stdout + r.stderr

        png = engine_dir / "scene.png"
        for p in (engine_dir / "scene.json", engine_dir / "scene.svg", png):
            assert p.is_file(), f"missing {p.name}"
        assert png.stat().st_size > 50_000
        uvtt = list(engine_dir.glob("*.uvtt"))
        assert uvtt, sorted(p.name for p in engine_dir.iterdir())
        # ticket 59: content, not existence — every scene door must ride in
        # the file as a CLOSED portal: Atlas places nothing for closed:false
        # ("window"), and the cave entrance used to be one (live: 6 portals
        # in the drowned-crypt .uvtt, 1 door in the published scene)
        scene = json.loads((engine_dir / "scene.json").read_text(encoding="utf-8"))
        doc = json.loads(uvtt[0].read_text(encoding="utf-8"))
        assert len(doc["portals"]) == len(scene["doors"]) >= 1, \
            (len(doc["portals"]), len(scene["doors"]))
        assert all(p["closed"] is True for p in doc["portals"]), \
            [p.get("closed") for p in doc["portals"]]
        assert doc["resolution"]["map_size"]["x"] < 100, doc["resolution"]  # cells, not px

        artifacts = tmp_path / site
        shutil.copytree(engine_dir, artifacts)  # the copy-out half of D4
        assert (artifacts / "scene.svg").is_file()
        assert (artifacts / "scene.png").is_file()
    finally:
        shutil.rmtree(engine_dir, ignore_errors=True)  # scratch, not canon


def test_fmg_headless_seam(tmp_path):
    """POST /world step 1 runs, verbatim (docs/map-pipeline.md Tier 1):
    FMG_SEED=99 FMG_OUT=<tmp> node node_modules/vitest/vitest.mjs run
        src/generators/headless-export.test.ts   (cwd=Fantasy-Map-Generator)"""
    out = tmp_path / "fmg"
    r = run(["node", "node_modules/vitest/vitest.mjs", "run",
             "src/generators/headless-export.test.ts"],
            cwd=FMG, timeout=180, env={"FMG_SEED": "99", "FMG_OUT": str(out)})
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    dump = out / "headless-99.json"
    assert dump.is_file(), sorted(p.name for p in out.iterdir())
    assert dump.stat().st_size > 1_000_000
    data = json.loads(dump.read_text(encoding="utf-8"))
    assert "pack" in data  # the shape src/import_fmg.py parses

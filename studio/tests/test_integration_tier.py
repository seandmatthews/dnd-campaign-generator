"""Pins for the integration tier's harness itself (ticket 91) — fast-tier
tests that launch no engine: run-tests.py's INTEGRATION_NEEDS must name
only the git-ignored tool trees (a campaign file there made
`run-tests.py --all` SKIP the tier forever once the hand-made campaigns
were wiped), and the env the tier builds for its subprocesses must carry
the studio's one engine-locating variable pointed at a throwaway root,
never at the repo's real campaign-data/.
"""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _load_module(name, rel):
    """Import a repo file that is not a pytest collection target (the
    orchestrator script; the integration module, whose tests carry the
    `integration` marker) as a plain module."""
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_integration_needs_names_only_tools():
    """The tier is self-sufficient from tracked files, so the orchestrator's
    prerequisite list may name nothing but the tools: a campaign path there
    skips the tier on every machine that has the tools but no hand-made
    campaign (exactly what happened after campaign-data was wiped)."""
    rt = _load_module("integration_run_tests", "run-tests.py")
    tools = REPO / "dnd-mapping" / "tools"
    assert rt.INTEGRATION_NEEDS, "the tools check must stay non-empty"
    for p in rt.INTEGRATION_NEEDS:
        assert tools in Path(p).resolve().parents, \
            f"INTEGRATION_NEEDS names a non-tools path: {p}"


def test_integration_env_points_engines_at_throwaway_root(tmp_path):
    """The env the tier hands every subprocess mirrors engines._run:
    CAMPAIGN_DATA_ROOT set to the given (throwaway) root — the repo's real
    campaign-data/ is never the value — and the caller's env merges over
    it (FMG_SEED and friends)."""
    ti = _load_module("integration_tier_module",
                      "studio/tests/test_integration.py")
    env = ti.engine_env(data_root=tmp_path)
    assert env["CAMPAIGN_DATA_ROOT"] == str(tmp_path)
    assert env["CAMPAIGN_DATA_ROOT"] != str(REPO / "campaign-data")
    merged = ti.engine_env({"FMG_SEED": "99"}, data_root=tmp_path)
    assert merged["FMG_SEED"] == "99"
    assert merged["CAMPAIGN_DATA_ROOT"] == str(tmp_path)

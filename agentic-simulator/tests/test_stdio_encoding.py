"""The Windows console-encoding seam: configure_stdio(), pinned for real.

configure_stdio() (store.py, ticket 84) reconfigures stdout/stderr to
UTF-8 with replacement at every standalone CLI entry, because a Windows
console on a legacy OEM codepage (cp437 — cmd.exe's default `chcp 437` —
and friends) cannot encode the engine's em-dashes, ellipses, and curly
apostrophes: the first such character raised UnicodeEncodeError and
killed the run mid-output.

These tests drive REAL entry points as subprocesses, not the function.
How the non-UTF-8 console is emulated, cheaply and deterministically
(identical on every OS): the child runs with PYTHONUTF8=0 (UTF-8 mode off,
whatever the parent inherited) and PYTHONIOENCODING=cp437 — the documented
startup hook that chooses the stdio codec, so the child's stdout/stderr
wrap in a codec that cannot encode the payload, exactly as a cp437
console produces. Leaving PYTHONIOENCODING unset would NOT reproduce the
crash here: piped stdio resolves to the ANSI codepage (cp1252 on this
machine), which happens to carry —/…/’ and would merely mojibake, not
crash. configure_stdio()'s reconfigure overrides the startup codec — that
override IS the mechanism under test; with it neutralized every CLI in
this suite dies on UnicodeEncodeError instead (shown in ticket 95).
"""

import os
import pathlib
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))
import projects

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
FIXTURE = ROOT / "tests" / "fixtures" / "ruravaqan-state.yaml"

# Every module carrying an `if __name__ == "__main__"` standalone CLI.
CLI_MODULES = ("effects", "goals", "ingest", "projects", "tick", "views",
               "why")

TITLE = "The Ferryman\u2019s Ledger \u2014 tolls and arrears\u2026"


def _cp437_env():
    env = dict(os.environ)
    env["PYTHONUTF8"] = "0"
    env["PYTHONIOENCODING"] = "cp437"
    return env


def _run_cli(*args):
    """The real entry point, piped, on a cp437 stdio. The parent decodes
    strict UTF-8: with configure_stdio live the child writes UTF-8 bytes;
    the unfixed child does not get this far (it exits nonzero instead)."""
    return subprocess.run(
        [sys.executable, "-X", "utf8=0", str(SRC / args[0]), *args[1:]],
        capture_output=True, text=True, encoding="utf-8", env=_cp437_env(),
        check=False)  # the exit code IS the result under test


def _project_state(root):
    """A minimal valid state whose one project carries the non-ASCII title."""
    s = {"meta": {"clock": {"week": 8}}, "city": {"name": "Testburg"},
         "factions": [{"id": "wardens", "name": "The Wardens", "kind": "test",
                       "goal": "test",
                       "resources": {"coin": "medium", "muscle": "low",
                                     "legitimacy": "low"},
                       "disposition": {}}],
         "events": [], "rumors": []}
    proj, errs = projects.normalize_project(
        {"faction_id": "wardens",
         "title": TITLE,
         "objective": "Secure the concession before the spring auctions.",
         "target": 4, "visibility": "public", "requirements": {},
         "completion": {"text": "The Wardens acquired the ferry concession.",
                        "effects": [{"type": "set_resource",
                                     "faction_id": "wardens",
                                     "resource": "legitimacy",
                                     "expected_before": "low",
                                     "after": "medium",
                                     "reason": "Recognized standing."}]}},
        week=8, state=s, id_factory=lambda: "7b03")
    assert not errs, errs
    s["projects"] = [proj]
    state_path = root / "state.yaml"
    state_path.write_text(yaml.safe_dump(
        s, sort_keys=False, allow_unicode=True, width=100), encoding="utf-8")
    return state_path


def test_every_cli_entry_point_calls_configure_stdio():
    for name in CLI_MODULES:
        src = (SRC / f"{name}.py").read_text(encoding="utf-8")
        assert "configure_stdio(" in src, (
            f"src/{name}.py has a __main__ CLI but never calls "
            "configure_stdio() — a cp437 console crashes it on the first "
            "em-dash (ticket 84)")
    print("  stdio: every CLI entry point calls configure_stdio  OK")


def test_views_cli_survives_cp437_stdio_with_intact_payload():
    r = _run_cli("views.py", "reliquary", "--state", str(FIXTURE))
    assert r.returncode == 0, r.stderr
    # a fixture string that survives only byte-exact: the em-dash (U+2014)
    # is unrepresentable in cp437 — mojibake or a replacement char fails this
    assert "collateral \u2014" in r.stdout, r.stdout[:300]
    print("  stdio: views.py on cp437 stdio exits 0, em-dash intact  OK")


def test_projects_cli_survives_cp437_stdio_with_intact_payload():
    with tempfile.TemporaryDirectory() as d:
        state_path = _project_state(pathlib.Path(d))
        r = _run_cli("projects.py", "--report", "--state", str(state_path))
        assert r.returncode == 0, r.stderr
        assert TITLE in r.stdout, r.stdout[:300]
    print("  stdio: projects.py --report on cp437 stdio, title intact  OK")


def test_effects_cli_survives_cp437_stdio_with_intact_payload():
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        state_path = _project_state(root)
        session = root / "empty-session.yaml"
        session.write_text("", encoding="utf-8")
        r = _run_cli("effects.py", "--check", str(session),
                     "--state", str(state_path))
        assert r.returncode == 0, r.stderr
        assert "would apply \u2014 nothing written" in r.stdout, r.stdout[:300]
    print("  stdio: effects.py --check on cp437 stdio, summary intact  OK")


if __name__ == "__main__":
    test_every_cli_entry_point_calls_configure_stdio()
    test_views_cli_survives_cp437_stdio_with_intact_payload()
    test_projects_cli_survives_cp437_stdio_with_intact_payload()
    test_effects_cli_survives_cp437_stdio_with_intact_payload()
    print("all stdio encoding tests passed")

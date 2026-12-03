"""doctor --fix (H): repair planning and execution. Every probe and every
subprocess is faked — the suite never runs real npm or pip, and never
touches the real tool trees."""

import shutil

import pytest

import doctor


def _check(name, ok, detail="d", fix=None, required=True):
    return {"name": name, "ok": ok, "detail": detail, "fix": fix,
            "required": required}


def _fake_report(imports_ok=True, campaigns_ok=True):
    return {"ok": imports_ok and campaigns_ok, "checks": [
        _check("python", True, "Python 3.12.0"),
        _check("imports", imports_ok, "all importable" if imports_ok
               else "not importable: yaml (ModuleNotFoundError)",
               fix=None if imports_ok else "pip install -r studio/requirements.txt"),
        _check("engine: dnd-mapping", True, "runs"),
        _check("week run", True, "no week run in progress", required=False),
        _check("campaigns", campaigns_ok, "2 campaign(s)" if campaigns_ok
               else "campaigns/ does not exist",
               fix=None if campaigns_ok else "run python studio/assemble.py"),
    ]}


def _patch_all_probes(monkeypatch, settlemaker=True, fmg=True, npm=True):
    monkeypatch.setattr(doctor, "settlemaker_ok",
                        lambda root=None: (settlemaker, "probe"))
    monkeypatch.setattr(doctor, "fmg_ok",
                        lambda root=None: (fmg, "probe"))
    if npm:
        monkeypatch.setattr(doctor, "_npm_cmd", lambda args: ["npm", *args])
    else:
        monkeypatch.setattr(doctor, "_npm_cmd", lambda args: None)


# ------------------------------------------------------------------ probes


def test_settlemaker_probe_missing_tree_is_not_a_junction_problem(tmp_path):
    ok, why = doctor.settlemaker_ok(tmp_path / "nope")
    assert ok is True and "not installed" in why


def test_settlemaker_probe_missing_dist_is_broken(tmp_path):
    ok, why = doctor.settlemaker_ok(tmp_path)
    assert ok is False and "dist/index.js" in why


def test_settlemaker_probe_real_node_import(tmp_path):
    """The load probe itself: a file node can import passes, a missing
    import fails. (The only test here that shells out — node only.)"""
    if not shutil.which("node"):
        pytest.skip("node not on PATH")
    good = tmp_path / "dist" / "index.js"
    good.parent.mkdir()
    good.write_text("export default 42;\n", encoding="utf-8")
    ok, why = doctor._node_import_ok(good)
    assert ok is True and "loads" in why

    bad = tmp_path / "dist" / "broken.js"
    bad.write_text("import './does-not-exist.js';\n", encoding="utf-8")
    ok, why = doctor._node_import_ok(bad)
    assert ok is False and "will not load" in why


def test_fmg_probe(tmp_path):
    ok, _ = doctor.fmg_ok(tmp_path / "nope")
    assert ok is True
    ok, why = doctor.fmg_ok(tmp_path)
    assert ok is False and "vitest.mjs" in why
    marker = tmp_path / "node_modules" / "vitest"
    marker.mkdir(parents=True)
    (marker / "vitest.mjs").write_text("export {};\n", encoding="utf-8")
    ok, _ = doctor.fmg_ok(tmp_path)
    assert ok is True


def test_tool_tree_check_advice_agrees_with_the_fix_plan(monkeypatch,
                                                         tmp_path):
    """The report's fix column follows the same rule as --fix (ticket 68):
    on a bundle install a missing tool tree advises the reinstall/quarantine
    path — never npm, and never the dev-only setup-tools.py script the
    bundle does not carry; a dev checkout keeps the setup-tools advice."""
    monkeypatch.setattr(doctor, "FMG_DIR", tmp_path / "fmg")
    monkeypatch.setattr(doctor, "SETTLEMAKER_DIR", tmp_path / "settlemaker")

    monkeypatch.setattr(doctor, "is_bundle_install", lambda: True)
    for c in doctor.check_tool_trees():
        assert c["ok"] is False
        assert "npm" not in (c["fix"] or "").lower()
        assert "setup-tools.py" not in c["fix"]
        assert ".install-complete" in c["fix"]

    monkeypatch.setattr(doctor, "is_bundle_install", lambda: False)
    for c in doctor.check_tool_trees():
        assert "setup-tools.py" in c["fix"]


# -------------------------------------------------------------- plan_fixes


def test_plan_fixes_import_failure_plans_pip(monkeypatch):
    _patch_all_probes(monkeypatch)
    plans = doctor.plan_fixes(_fake_report(imports_ok=True))
    assert not plans  # healthy report -> nothing to do

    plans = doctor.plan_fixes(_fake_report(imports_ok=False))
    pip = [p for p in plans if p["name"] == "python packages"]
    assert len(pip) == 1 and pip[0]["do"] is True
    assert pip[0]["cmd"][-2:-1] == ["-r"]
    assert pip[0]["cmd"][-1].endswith("requirements.txt")
    assert "pip" in pip[0]["cmd"]


def test_plan_fixes_broken_tool_trees_plan_npm_install(monkeypatch):
    _patch_all_probes(monkeypatch, settlemaker=False, fmg=False)
    plans = doctor.plan_fixes(_fake_report())
    repairs = [p for p in plans if p["name"].startswith("npm install:")]
    assert {p["name"] for p in repairs} == {
        "npm install: settlemaker", "npm install: Fantasy-Map-Generator"}
    for p in repairs:
        assert p["do"] is True
        assert "install" in p["cmd"] and "--no-fund" in p["cmd"]
        assert p["env"] is None
        assert p["cwd"] in (doctor.SETTLEMAKER_DIR, doctor.FMG_DIR)


def test_plan_fixes_healthy_tools_plan_nothing(monkeypatch):
    _patch_all_probes(monkeypatch)
    plans = doctor.plan_fixes(_fake_report())
    assert not [p for p in plans if p["name"].startswith("npm install:")]


def test_plan_fixes_on_a_bundle_install_names_the_reinstall_never_npm(
        monkeypatch):
    """Ticket 68: on a release-bundle install the tool repair must never
    name npm — the bundle ships node_modules prebuilt and carries no npm
    (README.txt promises "nothing else"), so the old advice sent the
    friend to a tool the machine does not have. The repair is advice
    only: the antivirus-quarantine restore + the force-recopy reinstall."""
    _patch_all_probes(monkeypatch, settlemaker=False, fmg=False, npm=False)
    monkeypatch.setattr(doctor, "is_bundle_install", lambda: True)
    plans = doctor.plan_fixes(_fake_report())
    repairs = [p for p in plans if p["name"].startswith("tool repair:")]
    assert {p["name"] for p in repairs} == {
        "tool repair: settlemaker", "tool repair: Fantasy-Map-Generator"}
    for p in repairs:
        assert p["do"] is False and p["cmd"] is None and p["cwd"] is None
        assert "quarantine" in p["advice"].lower()
        assert ".install-complete" in p["advice"], \
            "the honest reinstall: same-exe reruns fast-path over the gap"
    # nothing in ANY plan names npm — not the names, not the advice
    for p in plans:
        blob = " ".join([p["name"], p["why"], p.get("advice") or ""])
        assert "npm" not in blob.lower(), blob


def test_plan_fixes_on_a_dev_checkout_keeps_the_npm_repair(monkeypatch):
    """The bundle branch must not eat the dev path: a checkout still gets
    the do=True npm plans (setup-tools.py's repair, for the developer
    machine that has npm)."""
    _patch_all_probes(monkeypatch, settlemaker=False)
    monkeypatch.setattr(doctor, "is_bundle_install", lambda: False)
    plans = doctor.plan_fixes(_fake_report())
    npm = [p for p in plans if p["name"] == "npm install: settlemaker"]
    assert len(npm) == 1 and npm[0]["do"] is True


def test_plan_fixes_without_npm_is_advice_only(monkeypatch):
    _patch_all_probes(monkeypatch, settlemaker=False, npm=False)
    plans = doctor.plan_fixes(_fake_report())
    repairs = [p for p in plans if p["name"].startswith("npm install:")]
    assert repairs and all(p["do"] is False and p["cmd"] is None
                           for p in repairs)
    assert all("node" in p["advice"].lower() for p in repairs)


def test_plan_fixes_missing_campaigns_is_advice_never_autorun(monkeypatch):
    _patch_all_probes(monkeypatch)
    plans = doctor.plan_fixes(_fake_report(campaigns_ok=False))
    camp = [p for p in plans if p["name"] == "campaigns"]
    assert len(camp) == 1
    assert camp[0]["do"] is False and camp[0]["cmd"] is None
    assert "assemble.py" in camp[0]["advice"]


def test_plan_fixes_defaults_to_a_live_report(monkeypatch):
    monkeypatch.setattr(doctor, "report", lambda: _fake_report())
    _patch_all_probes(monkeypatch)
    assert doctor.plan_fixes() == []


# ------------------------------------------------------------- apply_fixes


class _FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_apply_fixes_runs_only_do_plans(monkeypatch, capsys):
    calls = []

    def fake_run(cmd, cwd=None, env=None, timeout=600):
        calls.append((cmd, cwd, env))
        return _FakeProc(0, "linking node_modules\n+ 42 packages\n")

    monkeypatch.setattr(doctor, "_run_repair", fake_run)
    _patch_all_probes(monkeypatch, settlemaker=False)
    plans = doctor.plan_fixes(_fake_report(campaigns_ok=False))
    ran = doctor.apply_fixes(plans)

    assert ran == 1  # the tool repair; campaigns stays advice
    assert len(calls) == 1
    cmd, cwd, env = calls[0]
    assert cmd == ["npm", "install", "--no-audit", "--no-fund"]
    assert cwd == doctor.SETTLEMAKER_DIR
    assert env is None
    out = capsys.readouterr().out
    assert "[fixing]" in out and "[advice]" in out
    assert "assemble.py" in out
    assert "done (exit 0)" in out


def test_apply_fixes_reports_failure_and_continues(monkeypatch, capsys):
    procs = [_FakeProc(1, "", "boom"), _FakeProc(0, "ok\n")]

    def fake_run(cmd, cwd=None, env=None, timeout=600):
        return procs.pop(0)

    monkeypatch.setattr(doctor, "_run_repair", fake_run)
    _patch_all_probes(monkeypatch, settlemaker=False, fmg=False)
    plans = [p for p in doctor.plan_fixes(_fake_report())
             if p["name"] != "python packages"]
    assert len(plans) == 2
    ran = doctor.apply_fixes(plans)
    assert ran == 2
    out = capsys.readouterr().out
    assert out.count("FAILED") == 1
    assert "done (exit 0)" in out  # the second repair still ran


def test_apply_fixes_dry_only_narrates(monkeypatch, capsys):
    def forbidden(*a, **k):
        raise AssertionError("dry mode must not run repairs")
    monkeypatch.setattr(doctor, "_run_repair", forbidden)
    _patch_all_probes(monkeypatch, settlemaker=False)
    plans = doctor.plan_fixes(_fake_report())
    assert doctor.apply_fixes(plans, dry=True) == 0
    out = capsys.readouterr().out
    assert "[would run]" in out and "[fixing]" not in out


# ----------------------------------------------------------- the week flag


def test_week_run_check_absent_flag_is_ok(tmp_path):
    check = doctor.check_week_run(tmp_path / ".week-run-flag")
    assert check["ok"] is True
    assert check["required"] is False


def test_week_run_check_present_flag_is_reported(tmp_path):
    flag = tmp_path / ".week-run-flag"
    flag.write_text("", encoding="utf-8")
    check = doctor.check_week_run(flag)
    assert check["ok"] is False
    assert check["required"] is False
    assert ".week-run-flag" in check["detail"]


def test_week_run_check_defaults_to_engine_home():
    assert doctor.check_week_run()["name"] == "week run"


def test_week_run_check_is_part_of_run_all_checks(monkeypatch):
    monkeypatch.setattr(doctor, "find_key", lambda: "k")
    names = {c["name"] for c in doctor.run_all_checks(probe=lambda *a: (
        True, "coding endpoint fine", None))}
    assert "week run" in names


# ----------------------------------------------------------------- the CLI


def test_main_fix_performs_and_rechecks(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "report",
                        lambda: _fake_report(imports_ok=False))
    _patch_all_probes(monkeypatch, settlemaker=False)

    def fake_run(cmd, cwd=None, env=None, timeout=600):
        # pip for the imports plan, npm install for the broken tool tree
        assert ("pip" in cmd) or ("install" in cmd and "--no-fund" in cmd)
        return _FakeProc(0, "Successfully installed yaml-6.0.3\n")

    monkeypatch.setattr(doctor, "_run_repair", fake_run)
    rc = doctor.main(["--fix"])
    out = capsys.readouterr().out
    assert "[fixing]" in out and "pip" in out
    assert "Re-checking" in out
    assert rc == 1  # the faked post-fix report still fails -> honest exit


def test_main_fix_on_healthy_report_changes_nothing(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "report", lambda: _fake_report())
    _patch_all_probes(monkeypatch)

    def forbidden(*a, **k):
        raise AssertionError("nothing to fix -> no subprocess at all")
    monkeypatch.setattr(doctor, "_run_repair", forbidden)
    rc = doctor.main(["--fix"])
    out = capsys.readouterr().out
    assert "Nothing to fix automatically" in out
    assert rc == 0


def test_main_json_still_prints_the_api_shape(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "report", lambda: _fake_report())
    _patch_all_probes(monkeypatch)
    assert doctor.main(["--json"]) == 0
    import json
    body = json.loads(capsys.readouterr().out)
    assert body["ok"] is True and body["checks"][0]["name"] == "python"


def test_plan_fixes_repairs_vendor_patch_drift(tmp_path, monkeypatch):
    """Ticket 82:
    1. When FMG's installed headless runner drifts from vendor-patches/,
       plan_fixes() plans a patch-copy repair (not a no-op npm install)
       that copies the tracked file into place.
    2. check_engines() skips agentic-simulator when ENGINE_LOCK or
       engine_home_lock_held() is active, and holds ENGINE_LOCK during probe.
    """
    import engines

    fmg_dir = tmp_path / "dnd-mapping" / "tools" / "Fantasy-Map-Generator"
    (fmg_dir / "node_modules" / "vitest").mkdir(parents=True)
    (fmg_dir / "node_modules" / "vitest" / "vitest.mjs").write_text(
        "export {};\n", encoding="utf-8")
    installed = fmg_dir / "src" / "generators" / "headless-export.test.ts"
    installed.parent.mkdir(parents=True)
    installed.write_text("// old drifted runner\n", encoding="utf-8")

    tracked = (tmp_path / "dnd-mapping" / "vendor-patches" / "fmg"
               / "headless-export.test.ts")
    tracked.parent.mkdir(parents=True)
    tracked.write_text("// new patched runner\n", encoding="utf-8")

    monkeypatch.setattr(doctor, "PARENT", tmp_path)
    monkeypatch.setattr(doctor, "FMG_DIR", fmg_dir)
    monkeypatch.setattr(doctor, "SETTLEMAKER_DIR", tmp_path / "no-settlemaker")
    monkeypatch.setattr(doctor, "is_bundle_install", lambda: False)

    plans = doctor.plan_fixes(_fake_report())
    patch_plans = [p for p in plans if "vendor patch" in p["name"]]
    assert len(patch_plans) == 1, plans
    assert patch_plans[0]["do"] is True
    assert "npm" not in " ".join(patch_plans[0]["cmd"])

    # Applying the plan actually restores the file byte-for-byte
    ran = doctor.apply_fixes(patch_plans, dry=False, out=lambda _s: None)
    assert ran == 1
    assert installed.read_bytes() == tracked.read_bytes()
    assert doctor.fmg_ok(fmg_dir)[0] is True

    # 2. check_engines() respects ENGINE_LOCK and holds it across the probe
    sim_dir = tmp_path / "agentic-simulator"
    sim_dir.mkdir(parents=True)
    monkeypatch.setattr(engines, "AGENTIC_SIMULATOR", sim_dir)
    monkeypatch.setattr(engines, "week_flag_path",
                        lambda: tmp_path / "no-flag")
    monkeypatch.setattr(engines, "engine_home_lock_held", lambda: False)

    seen_lock_held = []

    def fake_run_py(root, script, timeout=30):
        if root == sim_dir:
            seen_lock_held.append(engines.ENGINE_LOCK.locked())
        return 0, ["ok"]

    monkeypatch.setattr(engines, "run_py", fake_run_py)
    doctor.check_engines()
    assert seen_lock_held == [True], seen_lock_held
    assert engines.ENGINE_LOCK.locked() is False

    # When engine_home_lock_held() is True, the simulator probe is skipped
    seen_lock_held.clear()
    monkeypatch.setattr(engines, "engine_home_lock_held", lambda: True)
    checks = doctor.check_engines()
    sim_check = next(c for c in checks if c["name"] == "engine: agentic-simulator")
    assert "skipped" in sim_check["detail"]
    assert seen_lock_held == []

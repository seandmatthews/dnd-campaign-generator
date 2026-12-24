"""Hardening wave: per-campaign mutation locks (409 on busy), the
interrupted-week flag + restore-on-boot, git-backed canon snapshots, the
Host allowlist middleware, and the rotating studio log.

Everything runs against temp dirs / temp git repos — no real engine, and
the real repo is never committed to (canon skips campaigns that live
outside the repo root)."""

import json
import logging
import os
import subprocess
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import canon
import engines
import jobs
import pytest
import server
import spine
from conftest import wait_for_job
from engines import (clear_week_flag, restore_interrupted_week,
                     write_week_flag)

BUSY = {"error": "another job is already modifying this campaign"}

@pytest.fixture(autouse=True)
def _no_leaked_campaign_locks():
    """Locks are process-global: a test that leaves one held would deadlock
    the next test's blocking acquire. First cancel anything still QUEUED
    (a queued job must never start against a torn-down environment — it
    would run after the monkeypatches unwound), then wait for the jobs
    registry to QUIESCE — releasing a lock a live job thread still holds
    breaks mutual exclusion mid-suite (the leaked week job in test_forecast
    once ran the real engine into every later test) — and only then clear
    anything a failed test left behind. threading.Lock has no owner thread,
    so release() clears it from here even when the test thread held it."""
    yield
    jobs.cancel_queued()
    jobs.wait_all(timeout=30.0)
    for lock in list(spine._CAMPAIGN_LOCKS.values()):
        try:
            lock.release()
        except RuntimeError:
            pass  # was not held


def fake_tick_ok(engine_root, script, *args, timeout=600, on_line=None, **kw):
    """The smallest engine that advances the clock to week 4."""
    world = engines.ENGINE_HOME
    world.mkdir(parents=True, exist_ok=True)
    world.joinpath("state.yaml").write_text(
        "meta:\n  clock:\n    week: 4\n", encoding="utf-8")
    chron = engines.engine_chronicle_dir()
    chron.mkdir(exist_ok=True)
    (chron / "0004-the-gate.md").write_text("# Week 4 — The Gate\n",
                                            encoding="utf-8")
    return 0, ["wardens HOLDS (quiet week)", "week 4 written"]


# ------------------------------------------------------- per-campaign locks


def test_week_queues_while_campaign_lock_held(client, tmp_spine_root,
                                              monkeypatch):
    """Ticket 02: a submission while another mutation runs is QUEUED (202 +
    queue position), not refused with a 409 — the confirm was given at
    submit time, so the queued week can run unattended when its turn comes.
    Here the holder is the test thread (any external writer behaves the
    same through the lock file); the queued job stays queued, is cancelled
    rather than leaking past the monkeypatches, and a fresh submission on
    the free campaign runs and releases the lock."""
    monkeypatch.setattr(engines, "ENGINE_HOME",
                        tmp_spine_root / "engine-home")
    monkeypatch.setattr(engines, "CHRONICLE_HOME",
                        tmp_spine_root / "chronicle")
    monkeypatch.setattr(engines, "run_py", fake_tick_ok)
    lock = spine.campaign_lock("testvale")
    assert lock.acquire(blocking=False)
    try:
        r = client.post("/api/campaign/testvale/simulation/week",
                        json={"confirm": True})
        assert r.status_code == 202
        body = r.json()
        assert body["queued"] is True and body["queue_position"] >= 1
        job = client.get(f"/api/jobs/{body['job_id']}").json()
        assert job["status"] == "queued", \
            "it must wait for the lock, not start behind the holder's back"
        # cancel while still queued: a failed assert must never leave a
        # week that runs after the fakes are gone
        assert client.post(f"/api/jobs/{body['job_id']}/cancel").status_code \
            == 200
    finally:
        lock.release()

    # once free, the submit goes through and the job releases the lock
    r = client.post("/api/campaign/testvale/simulation/week",
                    json={"confirm": True})
    assert r.status_code == 202
    job = wait_for_job(client, r.json()["job_id"], timeout=30.0)
    assert job["status"] == "done", job["error"]
    deadline = time.monotonic() + 5.0  # "done" can beat the drainer's release
    while time.monotonic() < deadline:
        if spine.campaign_lock("testvale").acquire(blocking=False):
            break
        time.sleep(0.02)
    else:
        raise AssertionError("the finished job never released the lock")


def test_world_gen_queues_while_campaign_lock_held(client, tmp_spine_root,
                                                   monkeypatch):
    """Ticket 02, same contract for a second job kind: the world-gen
    queues (202) behind whatever holds the campaign, stays queued until
    the holder lets go, and a cancel keeps it from leaking past the test."""
    def fake_run_node(engine_root, *args, timeout=600, on_line=None, env=None):
        out = Path(env["FMG_OUT"])
        out.mkdir(parents=True, exist_ok=True)
        (out / "headless-42.json").write_text("{}", encoding="utf-8")
        return 0, ["headless ok"]

    def fake_run_py(engine_root, script, *args, timeout=600, on_line=None):
        cands = engine_root / "worlds" / "candidates"
        cands.mkdir(parents=True, exist_ok=True)
        (cands / "headless-42.yaml").write_text(
            "summary: {nations: 1, settlements: 1}\n", encoding="utf-8")
        return 0, ["42.json -> headless-42.yaml: 1 nation, 1 settlement"]

    monkeypatch.setattr(engines, "run_node", fake_run_node)
    monkeypatch.setattr(engines, "run_py", fake_run_py)
    monkeypatch.setattr(engines, "DND_MAPPING", tmp_spine_root / "dnd-mapping")

    lock = spine.campaign_lock("testvale")
    lock.acquire()
    try:
        r = client.post("/api/campaign/testvale/world",
                        json={"seed": "42", "force": True})
        assert r.status_code == 202
        assert r.json()["queued"] is True
        job = client.get(f"/api/jobs/{r.json()['job_id']}").json()
        assert job["status"] == "queued"
        assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
    finally:
        lock.release()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if spine.campaign_lock("testvale").acquire(blocking=False):
            break
        time.sleep(0.02)
    else:
        raise AssertionError("the cancelled job never released the lock")
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == \
        "cancelled"


def test_approve_fastfails_while_a_job_holds_the_lock(client, tmp_spine_root):
    """The Phase 1 contract (approve BLOCKS until the running job's lock
    frees) became the bug: a week job holds the lock for its whole run — a
    30-minute ceiling — and a browser or proxy timeout on the way turned the
    eventual success into an error the DM had to guess about. Approve now
    fast-fails 409 under contention (the UI retries when the job ends) and
    approves normally once the lock is free."""
    pending = tmp_spine_root / "testvale" / "simulation" / "pending-week-7.yaml"
    pending.parent.mkdir(parents=True, exist_ok=True)
    pending.write_text(json.dumps({"entries": [
        {"id": "pw7-1", "when": "week 7", "title": "T", "text": "x",
         "source": "sim:week-7"}], "created": "2026-09-22T00:00:00+00:00",
        "week": 7}), encoding="utf-8")

    lock = spine.campaign_lock("testvale")
    lock.acquire()
    started = time.monotonic()
    r = client.post("/api/campaign/testvale/review/approve",
                    json={"file": "simulation/pending-week-7.yaml",
                          "all": True})
    assert r.status_code == 409, r.text
    assert "retry when it finishes" in r.json()["error"]
    assert time.monotonic() - started < 0.15, "it must not wait on the job"

    # the job finishes: the same approve goes through on its merits
    lock.release()
    r = client.post("/api/campaign/testvale/review/approve",
                    json={"file": "simulation/pending-week-7.yaml",
                          "all": True})
    # approve also returns `transaction` + `snapshot`
    body = r.json()
    body.pop("transaction", None)
    body.pop("snapshot", None)
    body.pop("fences", None)
    body.pop("fences_skipped", None)
    assert r.status_code == 200 and body == {
        "approved": 1, "entries": 1, "pages": 0, "pages_skipped": 0,
        "stubs": 0}


def test_lock_registry_returns_one_lock_per_campaign():
    assert spine.campaign_lock("a") is spine.campaign_lock("a")
    assert spine.campaign_lock("a") is not spine.campaign_lock("b")


# ------------------------------------------------- host allowlist middleware


def test_host_allowlist_accepts_loopback_and_testclient(client):
    assert client.get("/api/health").status_code == 200  # TestClient default
    for host in ("127.0.0.1:8765", "localhost:8765", "[::1]:8765",
                 "127.0.0.1", "localhost", "[::1]", "127.0.0.1:8765"):
        r = client.get("/api/health", headers={"host": host})
        assert r.status_code == 200, host


def test_host_allowlist_rejects_rebind_and_wrong_port(client):
    for host in ("evil.example", "evil.example:8765", "127.0.0.1.evil:8765",
                 "localhost:9999", ""):
        r = client.get("/api/health", headers={"host": host})
        assert r.status_code == 403, host
        assert r.json() == {"error": "unknown host header"}


def test_host_allowlist_port_follows_bound_port():
    assert server._host_allowed("127.0.0.1:8791", port=8791)
    assert server._host_allowed("localhost:8791", port=8791)
    assert server._host_allowed("[::1]:8791", port=8791)
    assert not server._host_allowed("127.0.0.1:8765", port=8791)
    assert not server._host_allowed("evil.example", port=8791)


def test_host_allowlist_studio_extra_hosts_env(client, monkeypatch):
    monkeypatch.setenv("STUDIO_EXTRA_HOSTS", "dm.example, partner.local")
    assert client.get("/api/health",
                      headers={"host": "dm.example"}).status_code == 200
    assert client.get("/api/health",
                      headers={"host": "partner.local"}).status_code == 200
    assert client.get("/api/health",
                      headers={"host": "still-evil.example"}).status_code == 403


# ------------------------------------------- cross-site mutation protection

# POST .../lore/obsidian is the ticket's own probe target: a no-body mutating
# endpoint whose execution is externally visible (it merges one entry into
# Obsidian's vault list). With OBSIDIAN_CONFIG pointed at a throwaway file,
# "nothing executed" is provable as "the config was never created".


def test_foreign_and_missing_origin_post_403_before_the_route(
        client, spine_root, monkeypatch, tmp_path):
    """Ticket 61: a browser sets Host: 127.0.0.1:<port> on cross-site
    requests too, so the Host allowlist alone does not stop a hostile page
    from firing no-preflight POSTs at no-body endpoints. A foreign Origin —
    or no proof at all — must 403 before any route runs: the obsidian
    endpoint never executes and the vault config is never written."""
    cfg = tmp_path / "obsidian.json"
    monkeypatch.setenv("OBSIDIAN_CONFIG", str(cfg))
    loopback = {"host": "127.0.0.1:8765"}

    r = client.post("/api/campaign/testvale/lore/obsidian",
                    headers={**loopback, "origin": "https://evil.example"})
    assert r.status_code == 403, r.text
    assert r.json() == {"error": "cross-site request refused"}
    assert not cfg.exists(), "a foreign-Origin POST must not execute"

    # missing Origin (and no fetch metadata): refused the same way
    r = client.post("/api/campaign/testvale/lore/obsidian",
                    headers=dict(loopback))
    assert r.status_code == 403, r.text
    assert r.json() == {"error": "cross-site request refused"}
    assert not cfg.exists()

    # Sec-Fetch-Site is checked only as the fallback: cross-site metadata
    # proves the hop was cross-site, even though it carries no Origin
    r = client.post("/api/campaign/testvale/lore/obsidian",
                    headers={**loopback, "sec-fetch-site": "cross-site"})
    assert r.status_code == 403, r.text
    assert not cfg.exists()

    # Origin decides over forged-looking fetch metadata: a foreign Origin
    # plus "same-origin" metadata is a non-browser forgery, refused
    r = client.post("/api/campaign/testvale/lore/obsidian",
                    headers={**loopback, "origin": "https://evil.example",
                             "sec-fetch-site": "same-origin"})
    assert r.status_code == 403, r.text
    assert not cfg.exists()

    # a hostile Host still wins first (the allowlist answers before the
    # origin proof is even consulted — same contract as the GET tests above)
    r = client.post("/api/campaign/testvale/lore/obsidian",
                    headers={"host": "evil.example", "origin":
                             "http://127.0.0.1:8765"})
    assert r.status_code == 403
    assert r.json() == {"error": "unknown host header"}
    assert not cfg.exists()


def test_same_origin_post_passes_unchanged(client, spine_root, monkeypatch,
                                           tmp_path):
    """Ticket 61: the UI's own shape — a same-origin POST from the page the
    studio served — passes exactly as before, on every loopback spelling;
    Sec-Fetch-Site: same-origin stands in for clients that omit Origin."""
    cfg = tmp_path / "obsidian.json"
    monkeypatch.setenv("OBSIDIAN_CONFIG", str(cfg))

    for host, origin in (("127.0.0.1:8765", "http://127.0.0.1:8765"),
                         ("localhost:8765", "http://localhost:8765"),
                         ("[::1]:8765", "http://[::1]:8765")):
        r = client.post("/api/campaign/testvale/lore/obsidian",
                        headers={"host": host, "origin": origin})
        assert r.status_code == 201, (host, r.text)
    assert cfg.exists(), "the endpoint executed and registered the vault"

    # and the metadata fallback: same-origin Sec-Fetch-Site without Origin
    cfg.unlink()
    r = client.post("/api/campaign/testvale/lore/obsidian",
                    headers={"host": "127.0.0.1:8765",
                             "sec-fetch-site": "same-origin"})
    assert r.status_code == 201, r.text
    assert cfg.exists()


def test_origin_proof_follows_bound_port():
    """Same contract as the Host allowlist: the accepted Origin carries the
    BOUND port (STUDIO_PORT at import), and https / wrong ports / non-
    loopback origins are not same-origin no matter the port."""
    assert server._same_origin("http://127.0.0.1:8791", port=8791)
    assert server._same_origin("http://localhost:8791", port=8791)
    assert server._same_origin("http://[::1]:8791", port=8791)
    assert not server._same_origin("http://127.0.0.1:8765", port=8791)
    assert not server._same_origin("https://127.0.0.1:8791", port=8791)
    assert not server._same_origin("http://evil.example:8791", port=8791)
    assert not server._same_origin("null", port=8791)
    assert not server._same_origin("", port=8791)

    headers = {"origin": "", "sec-fetch-site": "same-origin"}
    assert server._origin_allowed(headers, port=8791)
    assert not server._origin_allowed({"origin": "",
                                       "sec-fetch-site": "same-site"},
                                      port=8791)
    assert not server._origin_allowed({"origin": "", "sec-fetch-site":
                                       "cross-site"}, port=8791)
    assert not server._origin_allowed({}, port=8791)
    assert server._origin_allowed({"origin": "http://127.0.0.1:8791"},
                                  port=8791)
    assert not server._origin_allowed({"origin": "http://127.0.0.1:8765"},
                                      port=8791)


# -------------------------------------------- interrupted-week flag/restore


def _fake_engine_home(tmp_path):
    home = tmp_path / "engine-home"
    home.mkdir(parents=True, exist_ok=True)
    return home, home


def test_week_job_writes_flag_and_clears_it_in_finally(client, tmp_spine_root,
                                                       monkeypatch):
    monkeypatch.setattr(engines, "ENGINE_HOME",
                        tmp_spine_root / "engine-home")
    monkeypatch.setattr(engines, "CHRONICLE_HOME",
                        tmp_spine_root / "chronicle")
    seen = {}

    def fake_tick(engine_root, script, *args, timeout=600, on_line=None, **kw):
        flag = engines.week_flag_path()
        seen["during"] = flag.is_file()
        if seen["during"]:
            seen["doc"] = json.loads(flag.read_text(encoding="utf-8"))
        return fake_tick_ok(engine_root, script, *args, timeout=timeout,
                            on_line=on_line)

    monkeypatch.setattr(engines, "run_py", fake_tick)
    r = client.post("/api/campaign/testvale/simulation/week",
                    json={"confirm": True})
    assert r.status_code == 202
    job = wait_for_job(client, r.json()["job_id"])
    assert job["status"] == "done", job["error"]
    assert seen["during"] is True
    assert seen["doc"]["campaign"] == "testvale"
    assert seen["doc"]["started"]
    assert not engines.week_flag_path().exists()  # cleared after copy-out


def test_week_job_failure_clears_flag(client, tmp_spine_root, monkeypatch):
    monkeypatch.setattr(engines, "ENGINE_HOME",
                        tmp_spine_root / "engine-home")
    monkeypatch.setattr(engines, "CHRONICLE_HOME",
                        tmp_spine_root / "chronicle")

    def failing_tick(*args, **kw):
        return 1, ["boom"]

    monkeypatch.setattr(engines, "run_py", failing_tick)
    r = client.post("/api/campaign/testvale/simulation/week",
                    json={"confirm": True})
    job = wait_for_job(client, r.json()["job_id"])
    assert job["status"] == "error"
    assert not engines.week_flag_path().exists()  # finally ran anyway


def test_restore_restores_engine_state_from_bak(tmp_path, monkeypatch):
    home, world = _fake_engine_home(tmp_path)
    monkeypatch.setattr(engines, "ENGINE_HOME", home)
    (world / "state.yaml").write_text("half a tick", encoding="utf-8")
    (world / "state.yaml.bak").write_text("pre-week engine state",
                                          encoding="utf-8")
    write_week_flag("testvale")
    doc = json.loads(engines.week_flag_path().read_text(encoding="utf-8"))
    assert doc["campaign"] == "testvale" and doc["started"]

    info = restore_interrupted_week()
    assert info == {"campaign": "testvale", "restored": True}
    assert (world / "state.yaml").read_text(encoding="utf-8") == \
        "pre-week engine state"
    assert not engines.week_flag_path().exists()


def test_restore_without_bak_still_clears_flag(tmp_path, monkeypatch):
    home, world = _fake_engine_home(tmp_path)
    monkeypatch.setattr(engines, "ENGINE_HOME", home)
    (world / "state.yaml").write_text("half a tick", encoding="utf-8")
    write_week_flag("othervale")

    info = restore_interrupted_week()
    assert info == {"campaign": "othervale", "restored": False}
    assert not engines.week_flag_path().exists()
    # nothing destroyed when there is no backup to restore from
    assert (world / "state.yaml").read_text(encoding="utf-8") == "half a tick"


def test_restore_noop_without_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "ENGINE_HOME",
                        _fake_engine_home(tmp_path)[0])
    assert restore_interrupted_week() is None


def test_boot_lifespan_restores_and_reports_health(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    home, world = _fake_engine_home(tmp_path)
    monkeypatch.setattr(engines, "ENGINE_HOME", home)
    (world / "state.yaml").write_text("mid-tick garbage", encoding="utf-8")
    (world / "state.yaml.bak").write_text("last good engine state",
                                          encoding="utf-8")
    write_week_flag("testvale")

    with TestClient(server.app) as c:  # entering the client runs the lifespan
        r = c.get("/api/health")
        assert r.status_code == 200
        assert r.json()["week_run_in_progress"] is False  # restored + cleared
    assert (world / "state.yaml").read_text(encoding="utf-8") == \
        "last good engine state"


def test_health_reflects_flag_outside_boot(client, tmp_spine_root, monkeypatch):
    monkeypatch.setattr(engines, "ENGINE_HOME",
                        tmp_spine_root / "engine-home")
    monkeypatch.setattr(engines, "CHRONICLE_HOME",
                        tmp_spine_root / "chronicle")
    write_week_flag("testvale")
    try:
        assert client.get("/api/health").json()["week_run_in_progress"] is True
    finally:
        clear_week_flag()
    assert client.get("/api/health").json()["week_run_in_progress"] is False


# --------------------------------------------------- canon git snapshots


def _git(repo, *args):
    proc = subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, timeout=60)
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), \
        proc.stderr.decode("utf-8", "replace")


def _campaigns_root(tmp_path):
    """A temp campaigns root with a seeded campaign and NO git repo yet —
    canon must init it on demand (the workspace is its own nested repo)."""
    root = tmp_path / "campaigns"
    (root / "testvale" / "lore").mkdir(parents=True)
    (root / "testvale" / "lore" / "timeline.yaml").write_text(
        "entries: []\n", encoding="utf-8")
    return root


def test_canon_snapshots_into_a_campaigns_repo_it_creates(tmp_path, monkeypatch):
    root = _campaigns_root(tmp_path)
    monkeypatch.setattr(canon, "AVAILABLE", True)
    monkeypatch.setattr(spine, "CAMPAIGNS_ROOT", root)
    assert not (root / ".git").exists(), "test starts without the nested repo"

    timeline = root / "testvale" / "lore" / "timeline.yaml"
    timeline.write_text("entries:\n  - id: t0001\n", encoding="utf-8")
    sha = canon.snapshot("testvale", "campaign/testvale: approve 1 pending entries")
    assert sha
    rc, out, _ = _git(root, "log", "-1", "--format=%s")
    assert out.strip() == "campaign/testvale: approve 1 pending entries"
    rc, out, _ = _git(root, "log", "-1", "--format=%h")
    assert out.strip() == sha

    # only the campaign path is committed: a stray sibling is not swept in
    (root / "stray.txt").write_text("not canon", encoding="utf-8")
    timeline.write_text("entries:\n  - id: t0002\n", encoding="utf-8")
    canon.snapshot("testvale", "campaign/testvale: week 7 — the gate")
    rc, out, _ = _git(root, "status", "--porcelain")
    assert "?? stray.txt" in out  # still untracked -> was never committed

    # nothing to commit: a logged no-op, never an error
    assert canon.snapshot("testvale", "campaign/testvale: no-op") is None

    # an identity exists (set locally by canon if git had none configured)
    rc, out, _ = _git(root, "config", "--get", "user.email")
    assert out.strip()


def test_canon_message_truncated_to_72(tmp_path, monkeypatch):
    root = _campaigns_root(tmp_path)
    monkeypatch.setattr(canon, "AVAILABLE", True)
    monkeypatch.setattr(spine, "CAMPAIGNS_ROOT", root)
    (root / "testvale" / "lore" / "timeline.yaml").write_text(
        "entries:\n  - id: t0009\n", encoding="utf-8")
    canon.snapshot("testvale", "campaign/testvale: " + "x" * 200)
    rc, out, _ = _git(root, "log", "-1", "--format=%s")
    assert len(out.strip()) <= 72


def test_canon_noop_when_git_unavailable(monkeypatch):
    monkeypatch.setattr(canon, "AVAILABLE", False)
    assert canon.snapshot("testvale", "campaign/testvale: whatever") is None


def test_canon_works_wherever_the_campaigns_root_lives(tmp_spine_root, monkeypatch):
    """A relocated campaigns root (tests, portable set-ups) snapshots into
    ITS OWN nested repo — never into this (the real) parent repo."""
    monkeypatch.setattr(canon, "AVAILABLE", True)
    before = subprocess.run(
        ["git", "-C", str(spine.STUDIO_DIR.parent), "rev-parse", "HEAD"],
        capture_output=True, text=True).stdout
    sha = canon.snapshot("testvale", "campaign/testvale: relocated root")
    assert sha, "snapshot must work from a temp campaigns root"
    after = subprocess.run(
        ["git", "-C", str(spine.STUDIO_DIR.parent), "rev-parse", "HEAD"],
        capture_output=True, text=True).stdout
    assert before == after, "the parent repo must not move"


# --------------------------------------------------------- rotating log


def test_log_file_created_with_rotating_handler():
    handlers = [h for h in logging.getLogger("studio").handlers
                if isinstance(h, RotatingFileHandler)]
    assert handlers, "the studio logger must carry the rotating file handler"
    assert handlers[0].maxBytes == 1_000_000
    assert handlers[0].backupCount == 5
    # conftest sets STUDIO_LOG_FILE before importing server: the handler must
    # target that test-owned file, never the user's active studio.log
    assert Path(handlers[0].baseFilename).resolve() == \
        Path(os.environ["STUDIO_LOG_FILE"]).resolve()
    assert Path(handlers[0].baseFilename).is_file()


def test_log_path_env_override(tmp_path, monkeypatch):
    """STUDIO_LOG_FILE decides where the rotating log lives (absolute or
    studio-relative); the default is the data root's logs/ dir (ticket 35)."""
    custom = tmp_path / "logs" / "custom.log"
    monkeypatch.setenv("STUDIO_LOG_FILE", str(custom))
    assert server._log_file_path() == custom
    monkeypatch.setenv("STUDIO_LOG_FILE", "logs/relative.log")
    assert server._log_file_path() == server.STUDIO_DIR / "logs" / "relative.log"
    monkeypatch.delenv("STUDIO_LOG_FILE")
    assert server._log_file_path() == \
        spine.data_root() / "logs" / "studio.log"


def test_job_log_lines_mirror_into_the_log(client):
    """Job lines must reach the studio logger (which carries the rotating
    file handler). Asserting on our own handler instead of the shared
    studio.log file: a concurrently running studio server holds that file
    open, and its rotation then fails under the test (found 2026-09-23)."""
    marker = f"hardening-mirror-{time.monotonic_ns()}"
    captured = []

    class Capture(logging.Handler):
        def emit(self, record):
            captured.append(record.getMessage())

    handler = Capture()
    logging.getLogger("studio.jobs").addHandler(handler)
    try:
        def announce(log):
            log(f"mirror check {marker}")

        job_id = jobs.submit("fake", announce)
        assert wait_for_job(client, job_id)["status"] == "done"
    finally:
        logging.getLogger("studio.jobs").removeHandler(handler)
    assert any(marker in m for m in captured), captured[-5:]


def test_hostile_site_and_style_names_are_422_not_500(client, tmp_spine_root):
    """Reserved Windows device names and trailing dot/space cannot exist as
    directories — the studio knows this (campaign names refuse them) and now
    refuses them for site dirs and style files too, with the same readable
    422 instead of a raw OSError 500 from deep inside the pipeline."""
    for name in ("con", "nul", "trailing dot."):  # a trailing space cannot survive .strip()
        r = client.post("/api/campaign/testvale/maps/sites",
                        json={"kind": "dungeon", "name": name})
        assert r.status_code == 422, (name, r.text)
        assert "error" in r.json()
    r = client.post("/api/campaign/testvale/lore/style/con.txt",
                    json={"text": "a\nb\nc\n"})
    assert r.status_code == 422, r.text


# ------------------------------------------- ticket 71: sandbox & host pins


def test_campaign_file_sandbox_headers(client, tmp_spine_root):
    """/campaign-file serves sandboxed headers (CSP sandbox, nosniff,
    no-cache) and forces attachment download for active web extensions,
    resolving spine.campaigns_root() dynamically."""
    svg = tmp_spine_root / "testvale" / "world" / "map.svg"
    svg.parent.mkdir(parents=True, exist_ok=True)
    svg.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>",
                   encoding="utf-8")
    r = client.get("/campaign-file/testvale/world/map.svg")
    assert r.status_code == 200
    assert "sandbox" in r.headers.get("content-security-policy", "")
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("cache-control") == "no-cache"

    html = tmp_spine_root / "testvale" / "page.html"
    html.write_text("<script>alert(1)</script>", encoding="utf-8")
    r_html = client.get("/campaign-file/testvale/page.html")
    assert r_html.status_code == 200
    assert "sandbox" in r_html.headers.get("content-security-policy", "")
    assert "attachment" in r_html.headers.get("content-disposition", "")


def test_campaign_file_blocks_internal_paths(client, tmp_spine_root):
    """/campaign-file denies .git (including Windows trailing-dot `.git.`),
    .studio-transactions, .studio-jobs, .locks, .obsidian, and llm.env*."""
    (tmp_spine_root / ".git").mkdir(parents=True, exist_ok=True)
    (tmp_spine_root / ".git" / "HEAD").write_text("ref: refs/heads/main\n",
                                                  encoding="utf-8")
    (tmp_spine_root / "testvale" / ".studio-transactions" / "tx1").mkdir(
        parents=True, exist_ok=True)
    (tmp_spine_root / "testvale" / ".studio-transactions" / "tx1" /
     "manifest.json").write_text("{}", encoding="utf-8")
    (tmp_spine_root / "testvale" / "lore" / ".obsidian").mkdir(
        parents=True, exist_ok=True)
    (tmp_spine_root / "testvale" / "lore" / ".obsidian" / "app.json") \
        .write_text("{}", encoding="utf-8")
    (tmp_spine_root / "testvale" / "llm.env").write_text("LLM_API_KEY=x\n",
                                                         encoding="utf-8")
    for path in ("/campaign-file/.git/HEAD",
                 "/campaign-file/.git./HEAD",
                 "/campaign-file/testvale/.studio-transactions/tx1/manifest.json",
                 "/campaign-file/testvale/lore/.obsidian/app.json",
                 "/campaign-file/testvale/llm.env"):
        r = client.get(path)
        assert r.status_code == 404, (path, r.status_code)


def test_campaign_file_blocks_sessions_and_knowledge(client, tmp_spine_root):
    """Ticket 94: /campaign-file also denies the session store and the
    knowledge record (ticket 71 named both; nothing legitimate reads either
    here — the UI's fileUrl() only asks for maps, world/map.svg, and
    lore/prep pages) — at any depth, any case, and the Windows trailing-dot
    forms, while sibling files in the same directories still serve."""
    (tmp_spine_root / "sessions" / "leak").mkdir(parents=True, exist_ok=True)
    (tmp_spine_root / "sessions" / "leak" / "notes.md").write_text(
        "dm only\n", encoding="utf-8")
    camp = tmp_spine_root / "testvale"
    (camp / "sessions" / "s1").mkdir(parents=True, exist_ok=True)
    (camp / "sessions" / "s1" / "session.yaml").write_text(
        "notes: dm only\n", encoding="utf-8")
    (camp / "simulation").mkdir(parents=True, exist_ok=True)
    (camp / "simulation" / "knowledge.yaml").write_text(
        "restricted: true\n", encoding="utf-8")
    (camp / "simulation" / "state.yaml").write_text(
        "meta: {}\n", encoding="utf-8")
    (camp / "lore" / "prep").mkdir(parents=True, exist_ok=True)
    (camp / "lore" / "prep" / "2026-12-20-next-session.md").write_text(
        "# prep\n", encoding="utf-8")
    for path in ("/campaign-file/sessions/leak/notes.md",
                 "/campaign-file/testvale/sessions/s1/session.yaml",
                 "/campaign-file/testvale/Sessions/s1/session.yaml",
                 "/campaign-file/testvale/simulation/knowledge.yaml",
                 "/campaign-file/testvale/Simulation/KNOWLEDGE.yaml",
                 "/campaign-file/testvale/simulation/knowledge.yaml."):
        r = client.get(path)
        assert r.status_code == 404, (path, r.status_code)
    for path in ("/campaign-file/testvale/simulation/state.yaml",
                 "/campaign-file/testvale/lore/prep/"
                 "2026-12-20-next-session.md"):
        r = client.get(path)
        assert r.status_code == 200, (path, r.status_code)


def test_host_testserver_and_extra_hosts_origin(client, monkeypatch):
    """testserver is refused when STUDIO_ALLOW_TESTSERVER is unset;
    STUDIO_EXTRA_HOSTS and port-80 origins pass _same_origin()."""
    monkeypatch.delenv("STUDIO_ALLOW_TESTSERVER", raising=False)
    assert not server._host_allowed("testserver")
    r = client.get("/api/health", headers={"host": "testserver"})
    assert r.status_code == 403
    assert r.json() == {"error": "unknown host header"}

    assert server._same_origin("http://127.0.0.1", port=80)
    assert server._same_origin("http://localhost", port=80)
    assert not server._same_origin("http://localhost", port=8765)

    monkeypatch.setenv("STUDIO_EXTRA_HOSTS", "dm.local, gm.lan:9000")
    assert server._same_origin("http://dm.local", port=8765)
    assert server._same_origin("https://dm.local", port=8765)
    assert server._same_origin("http://dm.local:8765", port=8765)
    assert server._same_origin("http://gm.lan:9000", port=8765)
    assert not server._same_origin("http://evil.local", port=8765)


# ------------------------------------------- ticket 72: path containment pins


def test_proposals_load_blocks_path_traversal(client, tmp_spine_root, tmp_path):
    """Ticket 72: proposals.load() refuses relative (../../), absolute, and
    non-string extra artifact paths, and preserves exact CRLF bytes."""
    import proposals
    import yaml

    secret = tmp_path / "host-secret.yaml"
    secret.write_text("api_key: super-secret\n", encoding="utf-8")

    camp = tmp_spine_root / "testvale"
    bdir = camp / "simulation" / "proposals" / "20261202T000000-evil0001"
    (bdir / "artifacts" / "chronicle").mkdir(parents=True)
    (bdir / "artifacts" / "state.yaml").write_bytes(b"meta:\r\n  clock:\r\n    week: 4\r\n")
    (bdir / "artifacts" / "timeline-entries.yaml").write_text("[]\n", encoding="utf-8")
    (bdir / "artifacts" / "diff.json").write_text("{}\n", encoding="utf-8")

    # 1. Clean bundle preserves CRLF verbatim
    base_manifest = {
        "schema_version": 1,
        "proposal_id": "20261202T000000-evil0001",
        "kind": "simulated_week",
        "status": "pending",
        "artifacts": {"state": "artifacts/state.yaml",
                      "timeline_entries": "artifacts/timeline-entries.yaml",
                      "diff": "artifacts/diff.json"},
    }
    (bdir / "proposal.yaml").write_text(yaml.safe_dump(base_manifest), encoding="utf-8")
    loaded = proposals.load("testvale", "20261202T000000-evil0001")
    assert "\r\n" in loaded["state_text"]

    # 2. Traversal / absolute / non-string extra artifact paths refused
    for bad_rel in ("../../../../../host-secret.yaml", str(secret), ["a", "b"]):
        m = {**base_manifest,
             "artifacts": {**base_manifest["artifacts"], "leak": bad_rel}}
        (bdir / "proposal.yaml").write_text(yaml.safe_dump(m), encoding="utf-8")
        with pytest.raises(proposals.ProposalError):
            proposals.load("testvale", "20261202T000000-evil0001")
        r = client.get("/api/campaign/testvale/simulation/proposal")
        assert r.status_code == 422, (bad_rel, r.status_code, r.text)
        assert "super-secret" not in r.text

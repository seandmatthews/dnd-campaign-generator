"""Shared pytest fixtures: path setup, a fixture campaign tree, TestClient.

The spine root is a module-level constant (spine.CAMPAIGNS_ROOT) precisely so
tests can point it at tests/fixture-campaigns/ (or a writable copy of it)
instead of the real campaigns/ tree.
"""

import os
import shutil
import logging
import sys
import tempfile
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

STUDIO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(STUDIO_DIR))

# Point the app's rotating log at a test-owned file BEFORE importing server:
# server._setup_logging() runs at import time, and the default location is the
# user's active studio.log — a test run that rotates it while the live server
# holds the file open fails on Windows (WinError 32) and damages the user's log.
_TEST_LOG_DIR = Path(tempfile.mkdtemp(prefix="studio-test-logs-"))
os.environ["STUDIO_LOG_FILE"] = str(_TEST_LOG_DIR / "studio.log")
# TestClient sends Host: testserver without Origin — explicitly opt in for
# the test process (production refuses testserver, ticket 71).
os.environ["STUDIO_ALLOW_TESTSERVER"] = "1"

import server  # noqa: E402
import spine  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixture-campaigns"


@pytest.fixture(scope="session", autouse=True)
def _close_test_log_handlers():
    """Close test-owned log handlers at teardown so no file handle outlives
    the run (a later rollover or another process must never contend with a
    handler this session opened)."""
    yield
    for name in ("studio", "studio.server", "studio.jobs"):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            if isinstance(handler, RotatingFileHandler):
                logger.removeHandler(handler)
                handler.close()
    shutil.rmtree(_TEST_LOG_DIR, ignore_errors=True)


@pytest.fixture()
def spine_root(monkeypatch):
    """Read-only fixture campaigns root."""
    monkeypatch.setattr(spine, "CAMPAIGNS_ROOT", FIXTURES)
    return FIXTURES


@pytest.fixture()
def tmp_spine_root(spine_root, monkeypatch, tmp_path):
    """A writable copy of the fixture tree (for tests that PUT/write)."""
    dest = tmp_path / "campaigns"
    # .git never copies: a stray repo inside the fixtures (or a future one)
    # would make every snapshot in the copy a no-op ("nothing to commit")
    shutil.copytree(FIXTURES, dest,
                    ignore=shutil.ignore_patterns(".git"))
    monkeypatch.setattr(spine, "CAMPAIGNS_ROOT", dest)
    return dest


@pytest.fixture()
def client():
    from routers import system
    system._doctor_cache["at"] = None
    system._doctor_cache["report"] = None
    system._doctor_quick_cache["at"] = None
    system._doctor_quick_cache["report"] = None
    return TestClient(server.app)


def wait_for_job(client, job_id, timeout=10.0):
    """Poll GET /api/jobs/{id} until the job leaves queued/running."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


def tiny_fmg_dump(seed="42"):
    """A minimal but structurally real FMG headless dump (columnar cells,
    raw 0-placeholder lists) the studio renderer can actually draw. No
    engine calls in tests — this is what the fake FMG step 'writes'."""
    return {
        "info": {"version": "1.153.1-headless", "mapName": "Testland",
                 "seed": seed, "width": 100, "height": 80,
                 "generator": "node (headless GenerationPipeline)"},
        "settings": {"seed": seed,
                     "graph": {"width": 100, "height": 80, "points": 8}},
        "pack": {
            "vertices": {"p": [[0, 0], [100, 0], [100, 80], [0, 80],
                               [50, 10], [50, 70], [20, 40], [80, 40]]},
            "cells": {
                "v": [[0, 4, 6], [4, 1, 7], [1, 2, 7], [2, 5, 7],
                      [5, 3, 6], [3, 0, 6]],
                "f": [1, 2, 2, 2, 2, 1],
                "state": [0, 1, 1, 1, 1, 0],
            },
            # raw lists keep FMG's index-0 placeholder: index == id
            "features": [0, {"i": 1, "type": "ocean"},
                         {"i": 2, "type": "island", "land": True}],
            "states": [0, {"i": 1, "name": "Testonia", "color": "#aa4040",
                           "cells": [1, 2, 3, 4], "pole": [50, 40]}],
            "burgs": [0, {"i": 1, "name": "Provis", "x": 50.0, "y": 40.0,
                          "state": 1, "port": True, "capital": True}],
        },
    }


def poison_plain_write(monkeypatch, name_part=None):
    """(ticket 64) Patch pathlib.Path.write_text to write HALF the text and
    then die — the mid-write crash that leaves a truncated file behind
    when canon is written with plain write_text. spine.write_text_atomic
    never passes through Path.write_text (mkstemp + os.replace), so a
    write routed through it survives intact: a test asserting the FULL
    file after a call under this poison pins the atomic routing.
    name_part narrows the poison to matching filenames — a full job also
    writes files through the engine fakes, which must keep working."""
    real = Path.write_text

    def half_then_die(self, text, *a, **k):
        if name_part is None or name_part in self.name:
            real(self, text[: len(text) // 2], *a, **k)
            raise RuntimeError("simulated crash mid-write")
        return real(self, text, *a, **k)

    monkeypatch.setattr(Path, "write_text", half_then_die)

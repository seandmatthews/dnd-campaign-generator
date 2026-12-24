"""Ticket 52 pins: the friend-visible updater.

update.cmd is real cmd driving real native tools (powershell, curl,
certutil, robocopy), so the pins come in two layers:
text-shape asserts on the template (the contracts a glance cannot
prove — the robocopy guards, the keystroke gate, the hash compare),
and REAL end-to-end legs that run update.cmd against a scratch install
served by a local fake releases/latest — the exact friend flow, minus
the network. Windows-only: the updater is cmd by design.
"""

import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32",
                                reason="update.cmd is a Windows batch file")

REPO = Path(__file__).resolve().parents[2]
UPDATE_CMD = REPO / "release" / "templates" / "update.cmd"
LAUNCH_CMD = REPO / "release" / "templates" / "launch.cmd"

OLD_STAMP = "0.1.0+20261001000000+v0.2.0+atlas-0.7.1"
NEW_STAMP = "0.1.0+20261027000000+v0.2.0+atlas-0.7.1"


# ---------------- text-shape pins (no execution) ----------------

def test_the_swap_never_touches_packs_data_or_key():
    text = UPDATE_CMD.read_text(encoding="utf-8")
    # the /MIR excludes, as FULL paths (the install.cmd lesson: a bare
    # name would exclude same-named dirs at ANY depth)
    assert '"%UNPACK%\\campaign-data"' in text
    assert '"%DEST%\\campaign-data"' in text, \
        "the dest-side exclude is what survives a seedless payload"
    assert '"%DEST%\\campaigns"' in text
    assert '"%DEST%\\runtime"' in text
    assert '"%DEST%\\dnd-mapping\\tools"' in text
    assert '"%BACKUP%"' in text
    # the friend's key file and the installer's log survive /MIR
    assert "/XF llm.env install-log.txt" in text


def test_the_explicitness_contract():
    text = UPDATE_CMD.read_text(encoding="utf-8")
    assert "choice /C YN" in text, "updating needs a keystroke"
    assert "Already at" in text, "up-to-date must say so and stop"
    assert "Nothing was changed" in text, "every refusal says so"
    assert "UPDATE_API_BASE" in text, "the test seam exists"
    assert "certutil -hashfile" in text and "SHA256" in text
    assert "app-release:" in text, "the stamp block is what it parses"
    # the live e2e findings, pinned: the unpack gets ONE bounded retry
    # (AV races fresh downloads; since ticket 89 that is :unpack_payload,
    # not Expand-Archive), and a backup that survives the cleanup retry is
    # DISCLOSED, never silently claimed gone
    assert text.count("call :unpack_payload") == 2, \
        "the unpack retry must be exactly one bounded second try"
    assert "could not be removed just now" in text, \
        "a surviving backup must be disclosed in the success output"


def test_an_unverified_or_empty_unpack_never_reaches_the_mirror():
    """Ticket 89. The unpack used to be Expand-Archive, and a failed
    cmdlet does not fail `powershell -Command`: on CI's windows-latest
    runners it threw "Cannot find an overload for ExtractToDirectory",
    exited 0, and update.cmd took that 0 as a complete unpack. robocopy
    /MIR mirrored the empty unpack over the install and the updater
    printed "Updated". Pinned: the extraction is not Expand-Archive, it
    runs under Stop, refuses unsafe entry names and anything outside the
    unpack folder, and the unpack is verified against the release BEFORE
    the mirror."""
    text = UPDATE_CMD.read_text(encoding="utf-8")
    assert "Expand-Archive -" not in text, \
        "a failed Expand-Archive leaves powershell -Command exiting 0"
    assert text.count("call :unpack_payload") == 2, \
        "the unpack retry must stay exactly one"
    unpack = text[text.index("\n:unpack_payload"):]
    assert "$ErrorActionPreference='Stop'" in unpack
    for needle in (
            "[System.IO.Compression.ZipFile]::OpenRead($env:CS_ZIP)",
            "the payload archive is empty",
            "$name.Contains(':')",  # device-name suffix, alternate data stream
            "$name.StartsWith($bs+$bs+'.')",  # the \\.\ device-path prefix
            "$name.StartsWith($bs+$bs+'?')",  # the \\?\ device-path prefix
            "CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]",  # reserved device names
            "$target.StartsWith($root,[System.StringComparison]::OrdinalIgnoreCase)",
    ):
        assert needle in unpack, needle + " is missing from the unpack"
    # the verification reads the unpack's own stamp and gates the mirror
    mirror = text.index('robocopy "%UNPACK%" "%DEST%" /MIR')
    verify = text.index('/C:"app-release:" "%UNPACK%\\VERSION"')
    assert verify < mirror, "the unpack is verified before anything is mirrored"
    assert 'if not "%PAYLOAD_RELEASE%"=="%LATEST%"' in text[verify:mirror], \
        "the unpack must carry the release whose hash was just verified"
    assert '"%UNPACK%\\studio\\server.py"' in text[verify:mirror], \
        "the app itself must be in the pre-mirror check"
    # timeout.exe exits at once when stdin is redirected (it is, under the
    # tests, and for anyone scripting the updater), so "five seconds apart"
    # was "immediately": the waits must not depend on it
    assert "timeout /t" not in text
    assert text.count("Start-Sleep -Seconds 5") == 2, \
        "both bounded retries keep their five-second spacing"


def test_launch_cmd_never_invokes_the_updater():
    text = LAUNCH_CMD.read_text(encoding="utf-8")
    assert "update.cmd" not in text, "updating is the DM's gesture"


# ---------------- the fake releases/latest ----------------

@pytest.fixture()
def release_server():
    """A local stand-in for api.github.com
    /repos/.../releases/latest + the asset download."""
    state = {"tag": "v0.1.1", "zip_bytes": b"", "sha256": "",
             "asset_name": "", "bad_hash": False, "extra_assets": []}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/releases/latest":
                sha = "0" * 64 if state["bad_hash"] else state["sha256"]
                assets = list(state["extra_assets"]) + [{
                    "name": state["asset_name"],
                    "browser_download_url":
                        f"http://127.0.0.1:{state['port']}/asset",
                }]
                body = json.dumps({
                    "tag_name": state["tag"],
                    "assets": assets,
                    "body": f"asset: {state['asset_name']}\nsha256: {sha}\n",
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/asset":
                self.send_response(200)
                self.send_header("Content-Length",
                                 str(len(state["zip_bytes"])))
                self.end_headers()
                self.wfile.write(state["zip_bytes"])
            elif self.path == "/stale-asset":
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"stale")
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    state["port"] = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield state
    srv.shutdown()
    srv.server_close()


def version_block(stamp, release):
    return (f"{stamp}\napp-release: {release}\napp-commit: none\n"
            "tools-rev: fmg-1.153.1-d5cf359-sharp-0.33.5\n"
            "companion: v0.2.0 atlas-0.7.1\n")


def make_payload(stamp, release):
    """The 'latest release' app payload — new VERSION block, new app
    code, the dnd-mapping source (every real app payload carries it;
    its tools child is what the /XD guard protects), and no llm.env
    (app payloads never carry the key). Deliberately NO campaign-data
    seed: preservation must not depend on the payload carrying one."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("VERSION", (1980, 1, 1, 0, 0, 0)),
                   version_block(stamp, release))
        z.writestr(zipfile.ZipInfo("studio/server.py",
                                   (1980, 1, 1, 0, 0, 0)), "new app code\n")
        z.writestr(zipfile.ZipInfo("launch.cmd", (1980, 1, 1, 0, 0, 0)),
                   "rem new launcher\r\n")
        z.writestr(zipfile.ZipInfo("dnd-mapping/src/battlemap.py",
                                   (1980, 1, 1, 0, 0, 0)),
                   "new mapping code\n")
    return buf.getvalue()


def make_install(root, release, stamp=OLD_STAMP):
    """A synthetic older install: rotated key, campaign data, both
    once-shipped packs, an installer log, and a stray app file the new
    payload lacks (/MIR must delete it)."""
    (root / "studio").mkdir(parents=True)
    (root / "studio" / "server.py").write_text("old app code\n")
    (root / "studio" / "stray.txt").write_text("delete-me\n")
    (root / "runtime").mkdir()
    (root / "runtime" / "token.txt").write_text("keep-runtime\n")
    (root / "dnd-mapping" / "tools").mkdir(parents=True)
    (root / "dnd-mapping" / "tools" / "token.txt").write_text("keep-tools\n")
    (root / "campaign-data" / "campaigns" / "kept").mkdir(parents=True)
    (root / "campaign-data" / "campaigns" / "kept" / "campaign.yaml") \
        .write_text("name: kept\n")
    (root / "llm.env").write_bytes(b"LLM_API_KEY=rotated-by-the-friend\r\n")
    (root / ".install-complete").write_text(stamp + "\n")
    (root / "install-log.txt").write_text("installer was here\n")
    (root / "VERSION").write_text(version_block(stamp, release))


def run_update(install, server_state, keystroke="Y\r\n", api_base=None):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    env = {**os.environ,
           "CAMPAIGN_STUDIO_HOME": str(install),
           "UPDATE_API_BASE": api_base or
           f"http://127.0.0.1:{server_state['port']}/releases/latest",
           "STUDIO_PORT": str(free),
           "STUDIO_NO_BROWSER": "1"}
    return subprocess.run(["cmd", "/c", str(UPDATE_CMD)], input=keystroke,
                          capture_output=True, text=True, env=env,
                          timeout=300)


# ---------------- the real end-to-end legs ----------------

def test_update_lands_the_new_app_and_never_touches_the_guarded(
        tmp_path, release_server):
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    release_server["zip_bytes"] = make_payload(NEW_STAMP, "v0.1.1")
    release_server["asset_name"] = "CampaignStudio-app-0.1.0+test.zip"
    release_server["sha256"] = hashlib.sha256(
        release_server["zip_bytes"]).hexdigest()

    r = run_update(install, release_server)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Updated to v0.1.1" in r.stdout, r.stdout
    # the swap landed
    assert (install / "VERSION").read_text(encoding="utf-8") == \
        version_block(NEW_STAMP, "v0.1.1")
    assert (install / "studio" / "server.py").read_text() == "new app code\n"
    assert (install / "dnd-mapping" / "src" / "battlemap.py").read_text() \
        == "new mapping code\n"
    # .install-complete is a byte-copy of the new VERSION block (the
    # same contract install.cmd's fast-path fc /b relies on)
    assert (install / ".install-complete").read_text(encoding="utf-8") == \
        version_block(NEW_STAMP, "v0.1.1")
    # the /MIR deletion ran on the app surface
    assert not (install / "studio" / "stray.txt").exists()
    # the guarded survivors: key, data, both packs, installer log
    assert (install / "llm.env").read_bytes() == \
        b"LLM_API_KEY=rotated-by-the-friend\r\n"
    assert (install / "campaign-data" / "campaigns" / "kept" /
            "campaign.yaml").is_file()
    assert (install / "runtime" / "token.txt").read_text() == "keep-runtime\n"
    assert (install / "dnd-mapping" / "tools" /
            "token.txt").read_text() == "keep-tools\n"
    assert "installer was here" in (install / "install-log.txt").read_text()
    assert "update complete - v0.1.1" in \
        (install / "install-log.txt").read_text()
    # the snapshot cleaned up after a clean swap
    assert not (install / ".update-backup").exists()


def test_hash_mismatch_keeps_the_old_tree(tmp_path, release_server):
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    release_server["zip_bytes"] = make_payload(NEW_STAMP, "v0.1.1")
    release_server["asset_name"] = "CampaignStudio-app-0.1.0+test.zip"
    release_server["sha256"] = hashlib.sha256(
        release_server["zip_bytes"]).hexdigest()
    release_server["bad_hash"] = True

    r = run_update(install, release_server)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "does not match" in r.stdout, r.stdout
    assert (install / "VERSION").read_text(encoding="utf-8") == \
        version_block(OLD_STAMP, "v0.1.0")
    assert (install / "studio" / "server.py").read_text() == "old app code\n"
    assert (install / "llm.env").read_bytes().startswith(b"LLM_API_KEY=")
    zip_path = Path(os.environ["TEMP"]) / "cs-update-app.zip"
    assert not zip_path.exists(), "the unverifiable download is deleted"


def test_unreachable_release_list_changes_nothing(tmp_path, release_server):
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    r = run_update(install, release_server,
                   api_base="http://127.0.0.1:9/releases/latest")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "Nothing was changed" in r.stdout, r.stdout
    assert (install / "VERSION").read_text(encoding="utf-8") == \
        version_block(OLD_STAMP, "v0.1.0")


def test_already_current_is_a_polite_noop(tmp_path, release_server):
    install = tmp_path / "installed"
    make_install(install, "v0.1.1", stamp=NEW_STAMP)
    release_server["zip_bytes"] = make_payload(NEW_STAMP, "v0.1.1")
    release_server["asset_name"] = "CampaignStudio-app-0.1.0+test.zip"
    release_server["sha256"] = hashlib.sha256(
        release_server["zip_bytes"]).hexdigest()

    r = run_update(install, release_server)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Already at v0.1.1" in r.stdout, r.stdout
    assert (install / "studio" / "server.py").read_text() == "old app code\n"


def test_pre_stamp_install_gets_the_migration_message(tmp_path,
                                                      release_server):
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    (install / "VERSION").write_text(OLD_STAMP + "\n")  # no stamp block
    r = run_update(install, release_server)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "predates the updater" in r.stdout, r.stdout
    assert "full exe" in r.stdout, r.stdout


def test_running_studio_refuses_before_anything(tmp_path, release_server):
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    # occupy the probe port (STUDIO_PORT is chosen by run_update; take
    # a port and pass it occupied via a wrapper server)
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    occupied = blocker.getsockname()[1]
    env_probe = occupied
    release_server["zip_bytes"] = make_payload(NEW_STAMP, "v0.1.1")
    release_server["asset_name"] = "CampaignStudio-app-0.1.0+test.zip"
    release_server["sha256"] = hashlib.sha256(
        release_server["zip_bytes"]).hexdigest()
    try:
        env = {**os.environ,
               "CAMPAIGN_STUDIO_HOME": str(install),
               "UPDATE_API_BASE":
                   f"http://127.0.0.1:{release_server['port']}"
                   "/releases/latest",
               "STUDIO_PORT": str(env_probe),
               "STUDIO_NO_BROWSER": "1"}
        r = subprocess.run(["cmd", "/c", str(UPDATE_CMD)], input="Y\r\n",
                           capture_output=True, text=True, env=env,
                           timeout=300)
    finally:
        blocker.close()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "still running" in r.stdout, r.stdout
    assert (install / "studio" / "server.py").read_text() == "old app code\n"


# ---------------- ticket 74: safety, self-copy, partial recovery ----------------

def test_robocopy_errorlevel_captured_before_log():
    """Both install.cmd and update.cmd capture %ERRORLEVEL% into RC
    immediately after robocopy /MIR, before appending to install-log.txt."""
    for tpl in (UPDATE_CMD, REPO / "release" / "templates" / "install.cmd"):
        text = tpl.read_text(encoding="utf-8")
        mir = text.index(' /MIR /XD ')
        rc = text.index('set "RC=%ERRORLEVEL%"', mir)
        log = text.index('>> "%DEST%\\install-log.txt"', mir)
        chk = text.index("if %RC% GEQ 8", mir)
        assert mir < rc < log < chk, tpl.name


def test_update_cmd_tag_validation_self_copy_and_partial_recovery(
        tmp_path, release_server):
    """Ticket 74 end-to-end:
    1. Unsafe tag_name (& cmd injection) is refused BEFORE choice prompt.
    2. Non-https asset URL (e.g. file://) is refused.
    3. Install dir with apostrophe + parentheses (O'Brien (Test)) succeeds
       even when the payload carries a changed update.cmd (self-copy).
    4. Partial failed swap (VERSION already at latest, missing/mismatched
       .install-complete, existing .update-backup) does NOT say 'Already at'
       and preserves the existing .update-backup instead of wiping it."""
    # 1. Hostile tag_name refused before choice
    install = tmp_path / "O'Brien (Test)"
    make_install(install, "v0.1.0")
    payload = make_payload(NEW_STAMP, "v0.1.1")
    release_server["zip_bytes"] = payload
    release_server["asset_name"] = "CampaignStudio-app-0.1.1.zip"
    release_server["sha256"] = hashlib.sha256(payload).hexdigest()
    release_server["tag"] = "v0.1.1 & echo PWNED"

    r = run_update(install, release_server)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "PWNED" not in r.stdout
    assert "Nothing was changed" in r.stdout

    # 2. Normal update in path with ' and (), with update.cmd itself in payload
    release_server["tag"] = "v0.1.1"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("VERSION", (1980, 1, 1, 0, 0, 0)),
                   version_block(NEW_STAMP, "v0.1.1"))
        z.writestr(zipfile.ZipInfo("studio/server.py", (1980, 1, 1, 0, 0, 0)),
                   "new app code\n")
        z.writestr(zipfile.ZipInfo("update.cmd", (1980, 1, 1, 0, 0, 0)),
                   "rem drastically shorter update.cmd\r\n")
    payload2 = buf.getvalue()
    release_server["zip_bytes"] = payload2
    release_server["sha256"] = hashlib.sha256(payload2).hexdigest()
    # Run the copy INSIDE install so robocopy /MIR overwrites the invoked file
    (install / "update.cmd").write_bytes(UPDATE_CMD.read_bytes())
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    env = {**os.environ,
           "CAMPAIGN_STUDIO_HOME": str(install),
           "UPDATE_API_BASE":
               f"http://127.0.0.1:{release_server['port']}/releases/latest",
           "STUDIO_PORT": str(free),
           "STUDIO_NO_BROWSER": "1"}
    r = subprocess.run(["cmd", "/c", str(install / "update.cmd")],
                       input="Y\r\n", capture_output=True, text=True,
                       env=env, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Updated to v0.1.1" in r.stdout
    assert (install / "studio" / "server.py").read_text() == "new app code\n"
    assert (install / "update.cmd").read_text().strip() == \
        "rem drastically shorter update.cmd"

    # 3. Partial failed swap recovery: VERSION already says v0.1.1, but
    # .install-complete is missing and .update-backup holds clean prior files.
    # Re-running update.cmd must NOT say 'Already at' and must keep backup
    # until the swap succeeds, then finish cleanly.
    (install / ".install-complete").unlink()
    (install / "studio" / "server.py").write_text("half-broken\n")
    (install / ".update-backup" / "studio").mkdir(parents=True)
    (install / ".update-backup" / "studio" / "sentinel.txt").write_text(
        "clean-old-backup\n")
    # Force a hash mismatch first to prove backup is NOT wiped before verify
    release_server["bad_hash"] = True
    r_fail = run_update(install, release_server)
    assert r_fail.returncode == 1
    assert "Already at" not in r_fail.stdout
    assert (install / ".update-backup" / "studio" / "sentinel.txt").is_file()
    # Now valid hash succeeds and repairs studio/server.py
    release_server["bad_hash"] = False
    r_ok = run_update(install, release_server)
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    assert "Keeping existing backup" in r_ok.stdout
    assert (install / "studio" / "server.py").read_text() == "new app code\n"
    assert (install / ".install-complete").read_text(encoding="utf-8") == \
        version_block(NEW_STAMP, "v0.1.1")


# ---------------- ticket 98: v0.1.1 shipped-updater hijack bridge ----------------

FIXTURES = Path(__file__).resolve().parent / "fixtures"
# The two updaters that shipped in v0.1.1, as the bytes that shipped -
# stored byte for byte (-text in .gitattributes: cmd.exe resumes inside a
# batch file by byte offset, so no checkout may touch their line endings;
# the full exe carried 0a4174b with LF). resume = the byte cmd.exe holds
# right after the script's own robocopy /MIR line, counted in those bytes.
#   rev        where it shipped                                 sha256  resume
SHIPPED_UPDATERS = (
    ("0a4174b", "the full exe of 2026-10-26, 8,671 bytes with LF line endings",
     "adbea7c2a0157e31390d3dd42687c7a8af6b7ac0ea2a77299ad9d8c2f6dbe9e6", 7838),
    ("387d110", "the v0.1.1 GitHub app payload, 9,063 bytes with CRLF",
     "2b86531602285ce4f5c54f3aaf94e83d2f9d62d4f95b2cff25de3a9ba535fe46", 8209),
)
# 0a4174b with CRLF line endings is not known to have shipped anywhere -
# the exe's build tree was LF - but it is the form ticket 98 first
# assumed, and a third guard costs one line.
CRLF_0A4174B_OFFSET = 8024
BRIDGE_GUARD = b"if not defined CS_UPDATER_012 goto :bridge_old_updater"


def _crlf(raw):
    return raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def _resume_offset(raw_bytes):
    """The byte cmd.exe holds right after the script's robocopy /MIR
    line - counted in the bytes it is given, line endings included."""
    idx = raw_bytes.index(b'robocopy "%UNPACK%')
    return raw_bytes.index(b"\n", idx) + 1


def _stderr_signal(stderr):
    """stderr without curl's progress meter (its two header lines, its
    --:--:-- rulers and its rows of numbers): what is left is the
    updater's own - and every 'is not recognized' of a hijack."""
    keep = []
    for line in stderr.splitlines():
        s = line.strip()
        if not s or "Xferd" in s or "Dload" in s:
            continue
        if re.fullmatch(r"[\d\s:%.kMG\-]+", s):
            continue
        keep.append(line)
    return keep


def _assert_guard_at(template, offset, what):
    actual = template[offset:offset + len(BRIDGE_GUARD)]
    assert actual == BRIDGE_GUARD, (
        f"update.cmd byte {offset} ({what}) is {actual!r}, expected "
        f"{BRIDGE_GUARD!r} - re-pad the rem lines above the guards "
        "(release/README.md)")


def test_ticket_98_guard_lines_land_at_exact_shipped_resume_offsets():
    """Ticket 98 structural pin. Both updaters that shipped in v0.1.1
    (0a4174b and 387d110) lacked the self-copy, so their robocopy /MIR
    replaces them on disk and cmd.exe goes on reading the NEW update.cmd
    at the byte each had reached - 7,838 for 0a4174b as the full exe
    shipped it (LF) and 8,209 for 387d110 as the GitHub payload shipped
    it (CRLF). The fixtures are the bytes that shipped, pinned by hash; a
    guard line must START at each offset; and :bridge_old_updater captures
    ERRORLEVEL into RC BEFORE the log line can clobber it (ticket 74)."""
    crlf = _crlf(UPDATE_CMD.read_bytes())
    assert b'set "CS_UPDATER_012=1"\r\n' in crlf[:200], \
        "CS_UPDATER_012 must be defined at the top of the new script"
    assert crlf.count(BRIDGE_GUARD) == 3, "exactly one guard per pinned offset"
    for rev, shipped_in, digest, offset in SHIPPED_UPDATERS:
        fixture = FIXTURES / f"update-{rev}.cmd"
        assert fixture.is_file(), f"missing shipped fixture {fixture}"
        shipped = fixture.read_bytes()
        assert hashlib.sha256(shipped).hexdigest() == digest, (
            f"{fixture.name} is no longer the bytes that shipped in "
            f"{shipped_in} - a checkout or an editor rewrote it? It is "
            "-text in .gitattributes for exactly that reason")
        assert _resume_offset(shipped) == offset, rev
        _assert_guard_at(crlf, offset, f"{rev}, as shipped in {shipped_in}")
    exe = (FIXTURES / "update-0a4174b.cmd").read_bytes()
    assert _resume_offset(_crlf(exe)) == CRLF_0A4174B_OFFSET
    _assert_guard_at(crlf, CRLF_0A4174B_OFFSET,
                     "0a4174b with CRLF line endings")
    text = crlf.decode("utf-8")
    bridge = text[text.index("\n:bridge_old_updater"):]
    rc_pos = bridge.index('set "RC=%ERRORLEVEL%"')
    log_pos = bridge.index('>> "%DEST%\\install-log.txt"')
    chk_pos = bridge.index("if %RC% GEQ 8")
    assert rc_pos < log_pos < chk_pos, \
        ":bridge_old_updater must capture RC before logging (ticket 74 rule)"


@pytest.mark.parametrize("rev,shipped_in,digest,offset", SHIPPED_UPDATERS,
                         ids=[s[0] for s in SHIPPED_UPDATERS])
def test_shipped_v011_updater_bridges_cleanly_into_current_template(
        rev, shipped_in, digest, offset, tmp_path, release_server,
        monkeypatch):
    """Ticket 98 end-to-end pin: run each unmodified shipped v0.1.1
    update.cmd - the bytes that shipped - against a scratch install
    serving a payload that carries the current release/templates/
    update.cmd. After robocopy /MIR swaps update.cmd out from under
    cmd.exe, execution must jump straight into :bridge_old_updater: no
    stray command first (nothing on stderr but curl's meter), robocopy's
    own exit code intact, the swap finished, .install-complete stamped,
    .update-backup and the %TEMP% leftovers removed, exit 0.

    The 0a4174b leg is the one ticket 98 got wrong first: its fixture was
    reconstructed from git with CRLF line endings (resume at 8,024), but
    the exe shipped it with LF (resume at 7,838). Guarded at 8,024 only,
    this leg ran one garbage command - '----' is not recognized - fell
    through to that guard with ERRORLEVEL 9009, and the bridge refused a
    swap that had succeeded: exit 1, no completion stamp, backup kept."""
    scratch = _scratch_temp(tmp_path, monkeypatch)
    install = tmp_path / f"installed-{rev}"
    make_install(install, "v0.1.1", stamp=OLD_STAMP)
    shipped = (FIXTURES / f"update-{rev}.cmd").read_bytes()
    assert hashlib.sha256(shipped).hexdigest() == digest
    (install / "update.cmd").write_bytes(shipped)

    v012_stamp = "0.1.2+20261223000000+v0.2.0+atlas-0.7.1"
    payload = _zip_of([
        ("VERSION", version_block(v012_stamp, "v0.1.2")),
        ("studio/server.py", "new v0.1.2 app code\n"),
        ("dnd-mapping/src/battlemap.py", "new mapping code\n"),
        ("update.cmd", UPDATE_CMD.read_bytes()),
    ])
    release_server["tag"] = "v0.1.2"
    release_server["zip_bytes"] = payload
    release_server["asset_name"] = "CampaignStudio-app-0.1.2+test.zip"
    release_server["sha256"] = hashlib.sha256(payload).hexdigest()

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    # A double-click hands update.cmd no PowerShell 7 module path. GitHub's
    # steps run under pwsh, whose PSModulePath reaches Windows PowerShell
    # 5.1 through python and cmd; 5.1 then loads pwsh's Archive module and
    # the shipped scripts' Expand-Archive throws "Cannot find an overload
    # for ExtractToDirectory" - ticket 89's empty unpack, not the bridge
    # under test. Without the variable, 5.1 builds its own default.
    env = {**{k: v for k, v in os.environ.items()
              if k.upper() != "PSMODULEPATH"},
           "TEMP": str(scratch),
           "TMP": str(scratch),
           "CAMPAIGN_STUDIO_HOME": str(install),
           "UPDATE_API_BASE":
               f"http://127.0.0.1:{release_server['port']}/releases/latest",
           "STUDIO_PORT": str(free),
           "STUDIO_NO_BROWSER": "1"}
    r = subprocess.run(["cmd", "/c", str(install / "update.cmd")],
                       input="Y\r\n", capture_output=True, text=True,
                       errors="replace", env=env, timeout=300)
    assert r.returncode == 0, f"{rev} failed:\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}"
    assert "Updated to v0.1.2" in r.stdout, r.stdout
    assert "Nothing was changed" not in r.stdout, r.stdout
    assert "Press any key" not in r.stdout, r.stdout
    assert _stderr_signal(r.stderr) == [], \
        f"unexpected stderr: {_stderr_signal(r.stderr)!r}"
    # swap landed + completion stamp matches new VERSION byte-for-byte
    assert (install / "VERSION").read_text(encoding="utf-8") == \
        version_block(v012_stamp, "v0.1.2")
    assert (install / ".install-complete").read_bytes() == \
        (install / "VERSION").read_bytes()
    assert (install / "studio" / "server.py").read_text() == \
        "new v0.1.2 app code\n"
    assert (install / "update.cmd").read_bytes() == UPDATE_CMD.read_bytes()
    assert not (install / "studio" / "stray.txt").exists()
    # cleanup complete: no .update-backup and no %TEMP% leftovers
    assert not (install / ".update-backup").exists()
    assert not (scratch / "cs-update-app.zip").exists()
    assert not (scratch / "cs-update-app").exists()
    assert not (scratch / "cs-update-meta.txt").exists()
    # guarded survivors untouched & completion logged
    assert (install / "llm.env").read_bytes() == \
        b"LLM_API_KEY=rotated-by-the-friend\r\n"
    assert (install / "campaign-data" / "campaigns" / "kept" /
            "campaign.yaml").is_file()
    assert (install / "runtime" / "token.txt").read_text() == "keep-runtime\n"
    assert (install / "dnd-mapping" / "tools" /
            "token.txt").read_text() == "keep-tools\n"
    log = (install / "install-log.txt").read_text(encoding="utf-8")
    assert "installer was here" in log
    # the bridge saw robocopy's own exit code (below 8 = nothing failed),
    # not a stray command's - the 9009 the 8,024-only layout produced
    assert re.search(r"update robocopy exit [0-7] \(target v0\.1\.2\)", log), log
    assert "update complete - v0.1.2" in log


# ---------------- updater hardening pins (v0.1.2) ----------------

def test_choice_eof_never_bypasses_consent_gate(
        tmp_path, release_server, monkeypatch):
    """choice /C YN returns ERRORLEVEL 0 on EOF / closed stdin; gating only
    on `if errorlevel 2` let 0 fall through and overwrite the install with
    zero keystroke. Positive `if not "%ERRORLEVEL%"=="1"` keeps current."""
    _scratch_temp(tmp_path, monkeypatch)
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    _serve(release_server, make_payload(NEW_STAMP, "v0.1.1"))
    r = run_update(install, release_server, keystroke="")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Kept current" in r.stdout, r.stdout
    assert "Updated to" not in r.stdout, r.stdout
    _assert_install_untouched(install)


def test_release_asset_matched_by_body_asset_name(
        tmp_path, release_server, monkeypatch):
    """When a re-uploaded release briefly carries an older CampaignStudio-app-*
    asset ahead of the new one, update.cmd matches the `asset:` filename in
    the release body instead of blindly grabbing Select-Object -First 1."""
    _scratch_temp(tmp_path, monkeypatch)
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    release_server["extra_assets"] = [{
        "name": "CampaignStudio-app-0.1.0+stale.zip",
        "browser_download_url":
            f"http://127.0.0.1:{release_server['port']}/stale-asset",
    }]
    _serve(release_server, make_payload(NEW_STAMP, "v0.1.1"))
    r = run_update(install, release_server)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Updated to v0.1.1" in r.stdout, r.stdout
    assert (install / "studio" / "server.py").read_text() == "new app code\n"


def test_interactive_pause_gated_on_studio_no_browser():
    """Double-clicking update.cmd must pause on exit so the friend can read
    Updated/Already at/error messages; headless runs (STUDIO_NO_BROWSER set)
    skip the pause."""
    text = UPDATE_CMD.read_text(encoding="utf-8")
    for label in ("\n:ok\n", "\n:fail\n", "\n:bridge_old_updater\n"):
        pos = text.index(label)
        chunk = text[pos:pos + 1600]
        assert "if not defined STUDIO_NO_BROWSER" in chunk, label
        assert "pause >nul" in chunk, label
    # ...and at every exit of the STAGED copy the pause comes BEFORE the
    # :drop_self_copy call. Its deleter fires one ping beat after it is
    # started; with the pause after it, it deleted the running script
    # under a friend still reading - seen live: exit code 1 and "The
    # system cannot find the path specified." after a GOOD update. (The
    # staging refusal deletes synchronously: it still executes from the
    # install, so its order is not pinned here.)
    staged = (text[text.index("Could not create temporary staging dir"):
                   text.index('set "ZIP=')]
              + text[text.index("\n:ok\n"):text.index("\nrem -- 93.")])
    exits = re.split(r"exit /b \d+", staged)
    assert len(exits) == 4, "the work-dir refusal, :ok and :fail"
    for block in exits[:-1]:
        assert "call :drop_self_copy" in block, block
        assert block.index("pause >nul") < block.index("call :drop_self_copy"), \
            "pause must precede :drop_self_copy:\n" + block


# ---------------- ticket 89: an unpack that is not a complete payload ----------------

def _zip_of(entries):
    """A payload from (name, bytes) pairs, in the shape make_payload uses."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), data)
    return buf.getvalue()


def _serve(release_server, payload):
    release_server["zip_bytes"] = payload
    release_server["asset_name"] = "CampaignStudio-app-0.1.1.zip"
    release_server["sha256"] = hashlib.sha256(payload).hexdigest()


def _assert_install_untouched(install):
    """The pre-update tree, byte for byte - the /MIR never ran."""
    assert (install / "VERSION").read_text(encoding="utf-8") == \
        version_block(OLD_STAMP, "v0.1.0")
    assert (install / ".install-complete").read_text() == OLD_STAMP + "\n"
    assert (install / "studio" / "server.py").read_text() == "old app code\n"
    assert (install / "studio" / "stray.txt").is_file()
    assert (install / "llm.env").read_bytes() == \
        b"LLM_API_KEY=rotated-by-the-friend\r\n"


def test_payload_without_version_never_reaches_the_mirror(
        tmp_path, release_server):
    """An unpack that carries no VERSION is not a payload. Before ticket 89
    the updater mirrored it over the install anyway - VERSION and studio/
    gone - and exited 0 with "Updated to"."""
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    _serve(release_server, _zip_of(
        [("studio/server.py", "new app code\n")]))
    r = run_update(install, release_server)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "Updated to" not in r.stdout, r.stdout
    assert "Nothing was changed" in r.stdout, r.stdout
    _assert_install_untouched(install)


def test_an_empty_archive_never_reaches_the_mirror(tmp_path, release_server):
    """The shape CI produced on every Windows leg for two weeks: an unpack
    with nothing in it. An archive with no entries is refused like a
    failed extraction - the mirror never runs from it."""
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    _serve(release_server, _zip_of([]))
    r = run_update(install, release_server)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "Updated to" not in r.stdout, r.stdout
    assert "Nothing was changed" in r.stdout, r.stdout
    _assert_install_untouched(install)


def test_a_refused_archive_entry_stops_the_update(tmp_path, release_server):
    """An entry the extractor must refuse stops the update at the first
    one: nothing is mirrored, not even the entries that would have
    extracted. Before ticket 89 the extractor only wrote an error for such
    an entry and moved on, and powershell -Command exited 0. One payload
    per refusal rule: a device-name suffix, a hop out of the unpack
    folder, a reserved device name."""
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    for bad in ("C:/evil.txt", "../../evil.txt", "NUL.txt"):
        _serve(release_server, _zip_of([
            ("VERSION", version_block(NEW_STAMP, "v0.1.1")),
            ("studio/server.py", "new app code\n"),
            (bad, "an entry the extractor must refuse\n"),
        ]))
        r = run_update(install, release_server)
        assert r.returncode == 1, bad + "\n" + r.stdout + r.stderr
        assert "Updated to" not in r.stdout, bad + "\n" + r.stdout
        assert "Nothing was changed" in r.stdout, bad + "\n" + r.stdout
        _assert_install_untouched(install)


# ---------------- ticket 93: the staging copy is removed again ----------------

def _scratch_temp(tmp_path, monkeypatch):
    """A disposable TEMP for update.cmd's staging, so these pins cannot be
    polluted by (or pollute) the developer's real TEMP - the updater used
    to leave one cs-update-self-* folder per run there (ticket 93)."""
    scratch = tmp_path / "temp"
    scratch.mkdir()
    monkeypatch.setenv("TEMP", str(scratch))
    monkeypatch.setenv("TMP", str(scratch))
    return scratch


def _wait_for_self_copy_gone(scratch, timeout=15.0):
    """The drop is detached (the running copy cannot synchronously delete
    the folder it executes from - see the template's :drop_self_copy), so
    poll briefly for the delete to land, bounded."""
    deadline = time.monotonic() + timeout
    leftover = sorted(p.name for p in scratch.glob("cs-update-self-*"))
    while leftover and time.monotonic() < deadline:
        time.sleep(0.25)
        leftover = sorted(p.name for p in scratch.glob("cs-update-self-*"))
    assert not leftover, \
        f"cs-update-self-* folders survived in {scratch}: {leftover}"


def test_the_self_copy_drop_is_detached():
    """Text shape of the ticket 93 mechanism. Every exit of the STAGED copy
    drops its folder, and it must be detached: a batch that deleted the
    folder it is executing from could not read its next line, so exit /b -
    the exit code with it - would never run. Only the staging failure
    deletes synchronously: THAT copy still executes from the install, not
    from the folder it just made."""
    text = UPDATE_CMD.read_text(encoding="utf-8")
    assert text.count("call :drop_self_copy") == 3, \
        "the staged copy's exits (work-dir refusal, ok, fail) all drop it"
    staging_fail = text[text.index("Could not stage updater copy"):]
    before_exit = staging_fail[:staging_fail.index("exit /b 1")]
    assert 'rmdir /s /q "%CS_SELF_DIR%"' in before_exit, \
        "the staging failure cleans its own (not executing) folder"
    drop_start = text.index("\n:drop_self_copy")
    drop = text[drop_start:text.index("\n:unpack_payload", drop_start)]
    assert 'start "" /b cmd /c' in drop, \
        "the drop from the running copy is detached, never synchronous"
    assert "%%CS_SELF_DIR%%" in drop, \
        "the child expands the path itself, so a hostile TEMP cannot " \
        "split this command line"


def test_a_successful_update_leaves_no_self_copy_in_temp(
        tmp_path, release_server, monkeypatch):
    """update.cmd stages itself into %TEMP%\\cs-update-self-* to survive
    its own /MIR swap (ticket 74) and used to never remove the folder -
    ticket 89's notes: 82 left behind by one day of suite runs. The
    success path must leave none."""
    scratch = _scratch_temp(tmp_path, monkeypatch)
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    _serve(release_server, make_payload(NEW_STAMP, "v0.1.1"))
    r = run_update(install, release_server)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Updated to v0.1.1" in r.stdout, r.stdout
    assert (install / "studio" / "server.py").read_text() == "new app code\n"
    _wait_for_self_copy_gone(scratch)


def test_a_refusal_leaves_no_self_copy_in_temp(
        tmp_path, release_server, monkeypatch):
    """Refusals before the swap reach the same :fail exit the successes
    pass - the folder must go there too. Two shapes: an unreachable
    release list (refuses before the keystroke) and a hash mismatch
    (refuses after the download)."""
    scratch = _scratch_temp(tmp_path, monkeypatch)
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    r = run_update(install, release_server,
                   api_base="http://127.0.0.1:9/releases/latest")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "Nothing was changed" in r.stdout, r.stdout
    assert "Could not stage updater copy" not in r.stdout, r.stdout
    _assert_install_untouched(install)
    _serve(release_server, make_payload(NEW_STAMP, "v0.1.1"))
    release_server["bad_hash"] = True
    r = run_update(install, release_server)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "does not match" in r.stdout, r.stdout
    _assert_install_untouched(install)
    _wait_for_self_copy_gone(scratch)


def test_the_partial_recovery_path_leaves_no_self_copy_in_temp(
        tmp_path, release_server, monkeypatch):
    """The recovery leg of ticket 74's test as its own pin: VERSION
    already at latest, .install-complete missing, a kept .update-backup.
    The run says 'Keeping existing backup', repairs the app - and leaves
    no staging copy behind."""
    scratch = _scratch_temp(tmp_path, monkeypatch)
    install = tmp_path / "installed"
    make_install(install, "v0.1.1", stamp=NEW_STAMP)
    (install / ".install-complete").unlink()
    (install / "studio" / "server.py").write_text("half-broken\n")
    (install / ".update-backup" / "studio").mkdir(parents=True)
    (install / ".update-backup" / "studio" / "sentinel.txt").write_text(
        "clean-old-backup\n")
    _serve(release_server, make_payload(NEW_STAMP, "v0.1.1"))
    r = run_update(install, release_server)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Keeping existing backup" in r.stdout, r.stdout
    assert (install / "studio" / "server.py").read_text() == "new app code\n"
    _wait_for_self_copy_gone(scratch)


def test_an_interactive_update_pauses_before_the_self_copy_is_dropped(
        tmp_path, release_server, monkeypatch):
    """The leg no other pin could see: every other run sets
    STUDIO_NO_BROWSER and never pauses. This one runs the updater the way
    a double-click does - the consent keystroke, then nothing while the
    friend reads "Press any key to close." long past the deleter's one
    ping beat, then a key. With the pause after :drop_self_copy (an
    ordering that reached this working tree uncommitted) the deleter had
    removed the running script meanwhile: exit code 1 and "The system
    cannot find the path specified." after a GOOD update."""
    scratch = _scratch_temp(tmp_path, monkeypatch)
    install = tmp_path / "installed"
    make_install(install, "v0.1.0")
    _serve(release_server, make_payload(NEW_STAMP, "v0.1.1"))
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    env = {k: v for k, v in os.environ.items() if k != "STUDIO_NO_BROWSER"}
    env.update({
        "CAMPAIGN_STUDIO_HOME": str(install),
        "UPDATE_API_BASE":
            f"http://127.0.0.1:{release_server['port']}/releases/latest",
        "STUDIO_PORT": str(free),
    })
    p = subprocess.Popen(["cmd", "/c", str(UPDATE_CMD)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, env=env)
    try:
        p.stdin.write("Y")  # the consent keystroke; the pipe stays open
        p.stdin.flush()
        # the swap is complete once the snapshot is cleaned up - the
        # script is then a few lines from its pause
        done = version_block(NEW_STAMP, "v0.1.1")
        stamp = install / ".install-complete"
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if (not (install / ".update-backup").exists() and stamp.is_file()
                    and stamp.read_text(encoding="utf-8") == done):
                break
            assert p.poll() is None, \
                f"the updater exited ({p.returncode}) before its pause"
            time.sleep(0.25)
        else:
            pytest.fail("the swap never completed")
        time.sleep(5)  # well past the deleter's one ping beat
        p.stdin.write("\r\n")
        p.stdin.flush()
        out, err = p.communicate(timeout=60)
    finally:
        if p.poll() is None:  # never leave an updater parked on a pipe
            p.kill()
    assert "Updated to v0.1.1" in out, out
    assert "Press any key to close." in out, out
    assert "cannot find the path" not in err.lower(), \
        "the deleter removed the running script during the pause:\n" + err
    assert p.returncode == 0, out + err
    assert stamp.read_text(encoding="utf-8") == done
    _wait_for_self_copy_gone(scratch)

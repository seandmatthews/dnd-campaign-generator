#!/usr/bin/env python3
r"""Build the one-file Windows release of Campaign Studio.

Output: release/dist/CampaignStudio-<version>.exe — a single
self-extracting installer (7-Zip's 7zSD stub + 7z payload + config,
concatenated). Double-clicking it extracts the payload to a temp dir and
runs install.cmd there, which mirrors the app into
"%LOCALAPPDATA%\Campaign Studio" (robocopy /MIR, but never touching the
campaign-data/ data dir) and starts launch.cmd from there; the browser
opens. Re-running a same-version exe just relaunches; a new version
refreshes the program in place and keeps the campaign data. The target
machine needs nothing installed:

  runtime/python      embeddable CPython 3.11 + requirements.txt installed
  runtime/node        official node.exe (the FMG tool tree wants >= 24)
  studio/, agentic-simulator/, dnd-mapping/, verification/
                      source, sibling layout identical to the repo (the
                      code hard-resolves these paths off the bundle root)
  dnd-mapping/tools/  FMG + settlemaker WITH node_modules — prebuilt here,
                      never rebuilt on the target (no npm at runtime)
  llm.env             LLM key resolved exactly the way the studio resolves
                      it on this machine (repo llm.env, else the ZCode
                      provider config) — drop with --no-key

Beside the exe the build stages BEFORE-YOU-RUN.txt (ticket 68): the
SmartScreen and antivirus guidance, readable BEFORE the first
double-click — README.txt has the same material but travels INSIDE the
exe, where the friend cannot open it yet. Share both files.

Usage:  python release/build_release.py [--no-key] [--no-smoke]
                                        [--campaigns] [--keep-work]
                                        [--sfx-only] [--app-payload-only]
A full build packs ONE stage three ways (ticket 51): the full exe as
always, plus the split payloads into release/dist —
  CampaignStudio-app-<stamp>.7z       studio + engine + dnd-mapping
                                      source + docs + launch scripts +
                                      the pinned companion (no runtimes,
                                      no tools, never a key) — what an
                                      update delivers
  CampaignStudio-runtime-*.7z         Python embeddable + node (ships once)
  CampaignStudio-tools-<rev>.7z       dnd-mapping/tools with node_modules
                                      (ships once; rev-bumps only when
                                      the vendor pins move)
--app-payload-only builds just the app payload (the CI release job):
no runtimes, no tools, no exe, and never a key.

Downloads (CPython embeddable, node, 7-Zip tools) are cached in
release/cache and verified against the SHA256s recorded in CHECKSUMS —
before a cached copy is reused and after every fresh fetch (ticket 67).
Staging and payload live in release/work. Stdlib only.
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RELEASE = REPO / "release"
CACHE = RELEASE / "cache"
WORK = RELEASE / "work"
DIST = RELEASE / "dist"
STAGE = WORK / "bundle"
TEMPLATES = RELEASE / "templates"

PY_VERSION = "3.11.9"
PY_MM = "311"
# Node pinned to an EXACT release (ticket 67): the builder used to take
# the live index's latest v24 on every build, so two exes with adjacent
# stamps could carry different node runtimes with no trace. v24.22.1 was
# the current v24 LTS when the pin landed (the FMG tool tree wants >= 24);
# bump by hand, pin and CHECKSUMS entry together.
NODE_VERSION = "v24.22.1"
# The avtt companion (dcg-avtt-integration) rides in the bundle at a
# pinned RELEASE TAG — tags only, never main (the companion's own ticket
# 07 discipline; design doc §4). The stamp records the tag + its
# ATLAS_PIN so an installed copy can say what it carries.
COMPANION_REPO = "https://github.com/seandmatthews/dcg-avtt-integration.git"
COMPANION_TAG = "v0.6.0"  # the 0.24.0 Atlas pin bump (companion ticket 25),
# with the fix for the piped scenes publish that crashed under the studio's
# own spawn (companion ticket 24). A bundle whose companion pins an older
# Atlas than the table runs warns and _inbox-degrades (ticket 133).
# The tag's COMMIT, resolved 2026-12-23 with `git ls-remote` (ticket 67):
# "tags are immutable" was wrong — a tag is a movable pointer server-side,
# so the pin is the commit SHA and the tag rides beside it for humans.
# The build cache must sit at the SHA and every fresh clone verifies
# against it; a moved tag fails the build instead of silently shipping a
# different companion.
COMPANION_REV = "f5d21eb15d325bd9410165b9772eed60840fc015"  # tag v0.6.0
COMPANION_CACHE = CACHE / "avtt-integration"
# Download pins (ticket 67): SHA256 of the exact bytes each cached
# artifact must carry, verified before the cache is reused and after
# every fetch. A mismatch deletes the cached copy, re-downloads ONCE, and
# fails the build if the bytes still disagree — a corrupted cache was
# trusted forever before, and a rotated upstream (get-pip.py rotates with
# pip releases) must force a re-pin, not float past silently. Resolved
# from the live sources 2026-10-25; bump pin+hash together. The LZMA SDK
# package carries no pin: it is a fallback chain of three versions (first
# one that answers), and only the 7zSD.sfx extracted FROM it ships.
CHECKSUMS = {
    f"python-{PY_VERSION}-embed.zip": (
        f"https://www.python.org/ftp/python/{PY_VERSION}/"
        f"python-{PY_VERSION}-embed-amd64.zip",
        "009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b"),
    "get-pip.py": (
        "https://bootstrap.pypa.io/get-pip.py",
        "f4448a01e3ab2914c65f4ca59d4cacba6b2dbde19a483fbac46587f8bbaff424"),
    f"node-{NODE_VERSION}-win-x64.zip": (
        f"https://nodejs.org/dist/{NODE_VERSION}/"
        f"node-{NODE_VERSION}-win-x64.zip",
        "d2046d28c2c3dcd211ac5145c0bf30e2047ef9dfb306693c8c6e2eccd8b95fa5"),
    "7zr.exe": (
        "https://www.7-zip.org/a/7zr.exe",
        "256feca8e274e5da655e2a284fabafd9f554365eb164862089dacd4e8276d282"),
}
# The installer SFX module (bin/7zSD.sfx) ships in the LZMA SDK package
# (the -extra packages stopped carrying it). Igor's minimal module extracts
# to a TEMP dir and runs RunProgram from there — hence the install.cmd step.
# Pinned by SHA256 (ticket 75): both the SDK archive and the extracted PE stub
# are verified before reuse and after extraction (raw pre-manifest + patched
# asInvoker bytes).
LZMA_SDK_VERSION = "2603"
LZMA_SDK_VERSIONS = [LZMA_SDK_VERSION]
LZMA_SDK_PINS = {
    f"lzma{LZMA_SDK_VERSION}.7z": (
        f"https://www.7-zip.org/a/lzma{LZMA_SDK_VERSION}.7z",
        "86c213f752520ab5325c310f50bef63ec344b56dd1c80b0246d06dc6cec953b2"),
}
SFX_RAW_SHA256 = "92194891840ce85cc528f44fd066a4acd708c75723e0721c10cb9850679c9ab9"
SFX_PATCHED_SHA256 = "fd8c735fa64f6628954e55bdb4be79bb9e7323e753b1eb29c7610f34d2a19961"
APP_VERSION = re.search(
    r'^version\s*=\s*"([^"]+)"', (REPO / "pyproject.toml").read_text(encoding="utf-8"), re.M
).group(1)


def _tools_rev():
    """Derive the tools-pack rev from the pins' single source of truth
    (setup-tools.py) — a name that cannot drift from what the pack
    actually carries (the ticket-53 stamp lesson: read it from the thing
    shipped, never restate it)."""
    text = (REPO / "setup-tools.py").read_text(encoding="utf-8")

    def pin(name):
        m = re.search(rf'^{name}\s*=\s*"([^"]+)"', text, re.M)
        if not m:
            raise SystemExit(f"FAILED: could not read {name} from "
                             "setup-tools.py — the tools-rev derivation "
                             "must move with the pins")
        return m.group(1)

    fmg_tag, settle_rev, sharp = (pin("FMG_TAG"), pin("SETTLE_REV"),
                                  pin("SHARP_PIN"))
    return f"fmg-{fmg_tag}-{settle_rev[:7]}-sharp-{sharp}"


TOOLS_REV = _tools_rev()
PORT_STAGE, PORT_SFX, PORT_UPDATE = 8791, 8793, 8795
PORT_PAYLOAD = 8797
# Second granularity on purpose: install.cmd's fast path compares VERSION
# byte-for-byte, and two rebuilds within one minute at %H%M granularity
# produced identical bytes — the second exe then skipped mirroring a
# CHANGED payload. With seconds, only the same exe (or a rebuild inside
# the same second, payload and stamp both identical) takes the fast path.
STAMP_FMT = "%Y%m%d%H%M%S"

# Never copied into the bundle, at any depth (name-based, per copy call).
# Ticket 75: also strip private prose findings, raw map saves, test suites,
# stray .env / llm.env* credentials (llm.env.example is copied directly via
# shutil.copy2, not copy_tree), and machine noise (*.log/*.bak/*.tmp).
IGNORE_BASE = [
    ".git", ".venv", "__pycache__", "*.pyc", ".pytest_cache",
    "findings", "raw", "tests", ".env", "llm.env*", "*.log", "*.bak", "*.tmp",
]

# The tracked templates build_stage copies INTO the payload — the files a
# --sfx-only rebuild's cached payload.7z can silently predate (ticket 68):
# the sfx iteration loop exists to iterate on exactly these, and a stale
# cache turns the verify green over a payload that lacks the edit.
TEMPLATE_NAMES = ["install.cmd", "launch.cmd", "export.cmd", "README.txt",
                  "update.cmd"]


def version_text(stamp, release, commit, tools_rev, companion_tag,
                 atlas_pin):
    """The staged VERSION content. Line 1 is the stamp install.cmd
    byte-compares — never change its shape. The block under it is what
    update.cmd (ticket 52) parses: which release this payload belongs
    to (CI writes the tag via GITHUB_REF_NAME, a handout exe is built
    with --release v0.1.1, anything else records 'local'), the commit,
    the tools-pack rev, and the companion pin."""
    return ("\n".join([
        f"{APP_VERSION}+{stamp}+{companion_tag}+atlas-{atlas_pin}",
        f"app-release: {release}",
        f"app-commit: {commit}",
        f"tools-rev: {tools_rev}",
        f"companion: {companion_tag} atlas-{atlas_pin}",
    ]) + "\n")


def stale_templates(payload):
    """Tracked templates modified after the cached payload was packed —
    the ones an --sfx-only rebuild would silently leave untested."""
    packed = payload.stat().st_mtime
    return [name for name in TEMPLATE_NAMES
            if (TEMPLATES / name).is_file()
            and (TEMPLATES / name).stat().st_mtime > packed]


# The payload split (ticket 51). Every file the stage carries belongs to
# exactly one of three payloads: runtime/ and dnd-mapping/tools/ churn
# only with the vendor pins and ship once; everything else is the app
# payload an update delivers. The pack step and the post-pack self-check
# both read this one mapping — the packed sets cannot disagree with it,
# and it cannot silently drop or double-count a file
# (studio/tests/test_payload_plan.py pins the seam).

def _is_key_file(rel):
    """True for live LLM credential files (llm.env / llm.env.* except the
    tracked llm.env.example template). Ticket 75: CampaignStudio-app-*.zip
    must NEVER carry a key, even when packed from a keyed local full stage."""
    name = str(rel).replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name == "llm.env" or (
        name.startswith("llm.env.") and name != "llm.env.example")


def payload_plan(files):
    """Map file paths (either separator, normalized to /) to the payload
    that carries them: 'runtime', 'tools', or 'app'. Pure — ownership is
    by path prefix and nothing else, so a name cannot leak between packs
    (only the exact subtrees 'runtime/' and 'dnd-mapping/tools/' are
    theirs; 'dnd-mapping/toolbox' or a top-level file named 'runtime'
    stays app). Live key files (llm.env) are excluded unconditionally so
    the distributable app payload is always keyless."""
    plan = {"runtime": set(), "tools": set(), "app": set()}
    for f in files:
        p = str(f).replace("\\", "/")
        if p.startswith("runtime/"):
            plan["runtime"].add(p)
        elif p.startswith("dnd-mapping/tools/"):
            plan["tools"].add(p)
        elif _is_key_file(p):
            continue
        else:
            plan["app"].add(p)
    return plan


def stage_files(root=None):
    """Every FILE under the stage as a /-separated relative path, minus
    the names the pack strips with -xr! — exactly what a payload pack
    can carry, so the plan over these files is checkable against the
    packed archives."""
    if root is None:
        root = STAGE
    out = set()
    for p in Path(root).rglob("*"):
        if not p.is_file():
            continue
        parts = p.relative_to(root).parts
        if any(part == "__pycache__" or part.endswith(".pyc")
               for part in parts):
            continue
        out.add("/".join(parts))
    return out


def step(msg):
    print(f"\n=== {msg} ===", flush=True)


def run(cmd, **kw):
    """subprocess.run with list args, echoing failures verbosely."""
    r = subprocess.run([str(c) for c in cmd], **kw)
    if r.returncode != 0:
        raise SystemExit(f"FAILED ({r.returncode}): {' '.join(str(c) for c in cmd)}")
    return r


def _sha256(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def download(url, dest, sha256=None):
    """Fetch url into dest (the cache). With a recorded sha256 the bytes
    are verified before REUSE and after every fetch (ticket 67 — a
    corrupted cached zip used to be trusted forever): one mismatch
    deletes the copy and re-downloads once; a second mismatch fails the
    build, because the pin is the provenance. Without a pin (the LZMA
    SDK fallback chain) the old trust-the-cache behavior stands."""
    if dest.exists():
        if sha256 is not None and _sha256(dest) != sha256:
            print(f"  cached  {dest.name} failed its sha256 check — "
                  "re-downloading once", flush=True)
            dest.unlink()
        else:
            print(f"  cached  {dest.name} ({dest.stat().st_size // 1024} KB)", flush=True)
            return dest
    print(f"  fetch   {url}", flush=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 campaign-studio-build"})
    with urllib.request.urlopen(req, timeout=180) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if sha256 is not None and _sha256(tmp) != sha256:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"FAILED: the fresh {dest.name} does not match its "
                         "recorded sha256 — upstream rotated or the "
                         "download is broken; re-pin CHECKSUMS or retry")
    tmp.rename(dest)
    return dest


def ensure_cache(full=True):
    if not full:
        # ticket 75: --app-payload-only packs via stdlib zipfile — never
        # touch the network or download rolling 7zr.exe in CI.
        step("cache: skipped (--app-payload-only packs with stdlib zipfile)")
        return None, None, None
    step("cache: python embeddable, get-pip, node, 7-zip sfx tools "
         "(every artifact sha256-verified against CHECKSUMS, ticket 67/75)")
    for name, (url, sha) in CHECKSUMS.items():
        download(url, CACHE / name, sha)

    sevenzr = CACHE / "7zr.exe"
    sdk = None
    for sdk_name, (sdk_url, sdk_sha) in LZMA_SDK_PINS.items():
        sdk = download(sdk_url, CACHE / sdk_name, sdk_sha)
        break
    if sdk is None:
        raise SystemExit("could not download the LZMA SDK package (7zSD.sfx source)")
    sfx = CACHE / "7zSD.sfx"
    if sfx.exists():
        got = _sha256(sfx)
        if got not in (SFX_PATCHED_SHA256, SFX_RAW_SHA256):
            print("  cached  7zSD.sfx failed its sha256 check — re-extracting",
                  flush=True)
            sfx.unlink()
    if not sfx.exists():
        run([sevenzr, "e", f"-o{CACHE}", "-y", sdk, "bin/7zSD.sfx"],
            stdout=subprocess.DEVNULL)
        if not sfx.exists():
            raise SystemExit("7zSD.sfx did not extract from the LZMA SDK package")
        got = _sha256(sfx)
        if got != SFX_RAW_SHA256:
            sfx.unlink(missing_ok=True)
            raise SystemExit(
                f"FAILED: extracted 7zSD.sfx sha256 ({got}) does not match "
                f"pinned SFX_RAW_SHA256 ({SFX_RAW_SHA256})")
    if sfx.read_bytes().find(b"asInvoker") < 0:
        embed_as_invoker_manifest(sfx)
    return sevenzr, sfx, CACHE / f"node-{NODE_VERSION}-win-x64.zip"


def _clear_readonly_and_retry(func, path, exc_info):
    """rmtree onerror for git-owned trees: pack files carry the read-only
    attribute, and os.unlink refuses them until it is cleared. An entry
    that vanished mid-walk (or a whole tree already gone) is fine — that
    is the outcome the walk wanted."""
    import stat
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except FileNotFoundError:
        pass


def kill_parked_chains(tdir):
    """The SFX's install.cmd `start`s launch.cmd under `cmd /K`, and the
    chain's final pause parks the wrapper with its CWD inside the test
    install — outliving every kill of the server itself, invisible to
    port checks, and holding the directory against the next run's rmtree
    (WinError 32; poisoned three builds in a row). Kill any process whose
    command line contains this exact test dir (passed via CS_KILL_TARGET
    with literal case-insensitive substring match — never string-interpolated
    into PowerShell -like, ticket 75). The querying powershell excludes
    itself by name; the builder's own command line never contains tdir."""
    target = str(tdir)
    if not target:
        return
    ps = (
        "$t = $env:CS_KILL_TARGET; "
        "if (-not $t) { exit 0 }; "
        "Get-CimInstance Win32_Process | Where-Object { "
        "$_.CommandLine -and "
        "$_.CommandLine.IndexOf($t, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 "
        "-and $_.Name -ne 'powershell.exe' } | ForEach-Object { "
        "taskkill /F /T /PID $($_.ProcessId) 2>$null }"
    )
    env = {**os.environ, "CS_KILL_TARGET": target}
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   env=env, capture_output=True)


def copy_tree(src, dst, extra_ignores=()):
    shutil.copytree(src, dst,
                    ignore=shutil.ignore_patterns(*IGNORE_BASE, *extra_ignores))


def _copy_campaign_tree(src, dst):
    """Copy one campaign directory for --campaigns, filtering through
    export_campaign.excluded() so transaction scratch, forecasts, logs,
    .git, .obsidian, and stray llm.env* files never ride along (ticket 75)."""
    studio_dir = str(REPO / "studio")
    if studio_dir not in sys.path:
        sys.path.insert(0, studio_dir)
    import export_campaign
    src = Path(src)
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for p in src.rglob("*"):
        rel = p.relative_to(src).as_posix()
        if export_campaign.excluded(rel):
            continue
        target = dst / rel
        if p.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif p.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)


def ensure_companion():
    """The pinned companion clone in the build cache: cloned once, reused
    while the cache sits exactly at the pin, re-cloned when the pin moves
    (the pin is COMPANION_REV, the tag's commit — a tag is a movable
    pointer server-side, so the old "tags are immutable" was wrong and the
    local `rev-parse <tag>^{commit}` check could bless a moved tag it had
    itself cloned; ticket 67) — same hygiene as setup-tools.py: an
    existing dir that is not a git clone is refused, never clobbered."""
    step(f"companion: dcg-avtt-integration pinned at {COMPANION_TAG} "
         f"({COMPANION_REV[:12]})")
    if COMPANION_CACHE.exists():
        head = subprocess.run(["git", "-C", str(COMPANION_CACHE),
                               "rev-parse", "HEAD"],
                              capture_output=True, text=True)
        if head.returncode == 0 \
                and head.stdout.strip().lower() == COMPANION_REV:
            print("  cache is at the pin")
            return
        if head.returncode != 0:
            raise SystemExit(f"FAILED: {COMPANION_CACHE} exists but is not a "
                             "git clone — move it aside first")
        # git marks pack files read-only; a plain rmtree dies on them
        # with WinError 5 (seen for real on the v0.1.0→v0.2.0 re-clone).
        shutil.rmtree(COMPANION_CACHE, onerror=_clear_readonly_and_retry)
    run(["git", "clone", "--depth", "1", "--branch", COMPANION_TAG,
         COMPANION_REPO, str(COMPANION_CACHE)])
    # ticket 67: the tag named here may have moved server-side between the
    # pin and this clone — HEAD must be the pinned commit, by SHA.
    head = subprocess.run(["git", "-C", str(COMPANION_CACHE),
                           "rev-parse", "HEAD"],
                          capture_output=True, text=True)
    if head.returncode != 0 \
            or head.stdout.strip().lower() != COMPANION_REV:
        raise SystemExit(
            f"FAILED: the fresh companion clone is at "
            f"{head.stdout.strip() or '<unresolvable>'}, not the pinned "
            f"commit {COMPANION_REV} (tag {COMPANION_TAG}) — the tag moved "
            "server-side; re-pin COMPANION_REV from the tag you trust")


def build_stage(node_zip):
    step("stage: copy sources (preserving the repo's sibling layout)")
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)

    copy_tree(REPO / "studio", STAGE / "studio", ("logs", "tests"))
    copy_tree(REPO / "agentic-simulator", STAGE / "agentic-simulator",
              ("tests",))
    copy_tree(REPO / "dnd-mapping", STAGE / "dnd-mapping", ("docs",))
    worlds = STAGE / "dnd-mapping" / "worlds"
    # tracked generation records only: runtime data lives under
    # campaign-data/ (ticket 35) and is staged fresh below
    shutil.rmtree(worlds / "sites", ignore_errors=True)
    if (worlds / "candidates").is_dir():
        for p in (worlds / "candidates").iterdir():  # build-machine scratch
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    (worlds / "raw").mkdir(exist_ok=True)
    if ARGS.app_payload_only:
        # the app payload never carries the tool tree — that is the
        # tools pack (ticket 51); a build-machine checkout has it, so
        # the stage drops it explicitly here.
        shutil.rmtree(STAGE / "dnd-mapping" / "tools", ignore_errors=True)
    copy_tree(REPO / "verification", STAGE / "verification")
    step("stage: avtt companion (pinned release: source + LICENSE, no .git)")
    # IGNORE_BASE strips .git — the bundle carries the pinned snapshot,
    # not a working copy (design doc §4: source + AGPL LICENSE intact,
    # the settlemaker precedent).
    copy_tree(COMPANION_CACHE, STAGE / "avtt-integration")
    # /tutorial reads <bundle root>/docs/for-new-gms/TUTORIAL.md — stage it
    # exactly there so the help modal's link works on installed copies too.
    # ATLAS.md travels with it (ticket 46): the at-the-table tutorial's
    # audience is installed copies.
    (STAGE / "docs" / "for-new-gms").mkdir(parents=True)
    shutil.copy2(REPO / "docs" / "for-new-gms" / "TUTORIAL.md",
                 STAGE / "docs" / "for-new-gms" / "TUTORIAL.md")
    shutil.copy2(REPO / "docs" / "for-new-gms" / "ATLAS.md",
                 STAGE / "docs" / "for-new-gms" / "ATLAS.md")
    shutil.copy2(REPO / "llm.env.example", STAGE / "llm.env.example")

    # the data home: seeded empty (launch.cmd points CAMPAIGN_DATA_ROOT
    # here; install.cmd keeps it across updates and seeds it on first
    # install). --campaigns copies your campaigns into it.
    (STAGE / "campaign-data" / "campaigns" / ".locks").mkdir(parents=True)
    if ARGS.campaigns:
        for camp in (REPO / "campaign-data" / "campaigns").iterdir():
            if camp.name != ".locks" and camp.is_dir():
                _copy_campaign_tree(
                    camp, STAGE / "campaign-data" / "campaigns" / camp.name)

    py = None
    if ARGS.app_payload_only:
        # CI mode: no runtimes in the stage (they are the runtime pack,
        # ticket 51) — the stamp read below goes through the builder's
        # own python instead.
        step("stage: runtimes skipped (--app-payload-only)")
    else:
        step("stage: bundled python (embeddable + pip + requirements.txt)")
        pydir = STAGE / "runtime" / "python"
        with zipfile.ZipFile(CACHE / f"python-{PY_VERSION}-embed.zip") as z:
            z.extractall(pydir)
        (pydir / f"python{PY_MM}._pth").write_text(
            f"python{PY_MM}.zip\n.\nLib/site-packages\nimport site\n", encoding="ascii")
        py = pydir / "python.exe"
        env = {**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
        pip_log = (WORK / "pip.log").open("w")
        try:
            run([py, CACHE / "get-pip.py", "--no-warn-script-location"],
                stdout=pip_log, stderr=subprocess.STDOUT, env=env)
            run([py, "-m", "pip", "install", "--no-warn-script-location",
                 "-r", REPO / "studio" / "requirements.txt"],
                stdout=pip_log, stderr=subprocess.STDOUT, env=env)
        finally:
            pip_log.close()

        step("stage: bundled node")
        with zipfile.ZipFile(node_zip) as z:
            info = next(n for n in z.namelist() if n.endswith("/node.exe"))
            (STAGE / "runtime" / "node").mkdir(parents=True, exist_ok=True)
            (STAGE / "runtime" / "node" / "node.exe").write_bytes(z.read(info))

    step("stage: llm.env")
    if ARGS.app_payload_only:
        print("  skipped: an app payload never carries the key — an "
              "update must not touch the installed llm.env (design §3)")
    elif ARGS.no_key:
        print("  skipped (--no-key): the bundle's sim/worldgen features "
              "will ask for a key")
    else:
        sys.path.insert(0, str(REPO / "studio"))
        from llm_client import resolve_config  # the studio's own resolution
        cfg = resolve_config()
        if not cfg["key"]:
            print("  WARNING: no LLM key resolvable on this machine — "
                  "bundling WITHOUT llm.env")
        else:
            base = cfg["url"].rsplit("/chat/completions", 1)[0]
            (STAGE / "llm.env").write_text(
                "# Campaign Studio LLM settings (baked in at build time).\n"
                f"LLM_BASE_URL={base}\n"
                f"LLM_API_KEY={cfg['key']}\n"
                f"LLM_MODEL={cfg['model']}\n", encoding="utf-8")
            print(f"  key ...{cfg['key'][-4:]}  base {base}  model {cfg['model']}")

    shutil.copy2(TEMPLATES / "launch.cmd", STAGE / "launch.cmd")
    shutil.copy2(TEMPLATES / "install.cmd", STAGE / "install.cmd")
    # the friend backup path (ticket 58): export.cmd beside launch.cmd,
    # driving the bundled python — README.txt's "Backing up" names it
    shutil.copy2(TEMPLATES / "export.cmd", STAGE / "export.cmd")
    # the friend-visible updater (ticket 52): rides the payload so every
    # install (first and updated) carries the current one
    shutil.copy2(TEMPLATES / "update.cmd", STAGE / "update.cmd")
    shutil.copy2(TEMPLATES / "README.txt", STAGE / "README.txt")
    # Build stamp included: install.cmd's fast path compares this file
    # byte-for-byte, so every rebuild is an update — no version bump to
    # remember when re-sharing. STAMP_FMT carries seconds; see its note.
    # The stamp also names the bundled companion's tag + its ATLAS_PIN
    # (ticket 53) — read from the staged companion by the bundled python,
    # so the stamp cannot drift from what actually shipped.
    r = run([(py or Path(sys.executable)), "-c",
             "import sys; sys.path.insert(0, sys.argv[1]); "
             "from avtt._version import VERSION, ATLAS_PIN; "
             "print(VERSION, ATLAS_PIN)",
             str(STAGE / "avtt-integration" / "src")],
            capture_output=True, text=True)
    try:
        companion_version, atlas_pin = r.stdout.split()
    except ValueError:
        raise SystemExit(f"FAILED: could not read the companion's version "
                         f"report: {r.stdout!r} / {r.stderr!r}")
    if f"v{companion_version}" != COMPANION_TAG:
        raise SystemExit(f"FAILED: the staged companion reports "
                         f"{companion_version} but the pin is {COMPANION_TAG}")
    stamp = time.strftime(STAMP_FMT)
    release = ARGS.release or os.environ.get("GITHUB_REF_NAME") or "local"
    (STAGE / "VERSION").write_text(
        version_text(stamp, release, os.environ.get("GITHUB_SHA") or "none",
                     TOOLS_REV, COMPANION_TAG, atlas_pin),
        encoding="ascii")


def wait_http(url, timeout_s):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return
        except OSError as e:
            last = e
        time.sleep(1)
    raise SystemExit(f"FAILED: {url} never came up ({last})")


def kill_port(port):
    """Kill whatever process is listening on the port (taskkill tree)."""
    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
    pids = {ln.split()[-1] for ln in out.splitlines()
            if f":{port}" in ln and "LISTENING" in ln}
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/T", "/PID", pid], capture_output=True)
    return pids


def smoke(port):
    step(f"smoke: boot the staged bundle on port {port}")
    py = STAGE / "runtime" / "python" / "python.exe"
    node = STAGE / "runtime" / "node" / "node.exe"
    run([py, "-c", "import fastapi, uvicorn, yaml; print('python deps ok')"])
    run([node, "--version"])
    env = {**os.environ, "STUDIO_PORT": str(port), "STUDIO_NO_BROWSER": "1"}
    log = (WORK / "smoke.log").open("w")
    # cmd /c mangles quoted absolute paths containing "&" — the repo's own
    # path did until the 2026-10-04 rename, and users' paths still can.
    # Invoke launch.cmd by RELATIVE name with the stage as cwd — no
    # absolute path ever reaches cmd's parser.
    proc = subprocess.Popen(["cmd", "/c", "launch.cmd"], env=env,
                            cwd=STAGE, stdout=log, stderr=subprocess.STDOUT)
    try:
        wait_http(f"http://127.0.0.1:{port}/", 60)
        wait_http(f"http://127.0.0.1:{port}/tutorial", 30)
        wait_http(f"http://127.0.0.1:{port}/atlas", 30)
        print("  /, /tutorial and /atlas -> 200; killing server")
    finally:
        kill_port(port)
        if proc.poll() is None:
            proc.kill()
        log.close()
    if kill_port(port):
        raise SystemExit(f"FAILED: port {port} still busy after kill")
    step("smoke: the friend backup path (export.cmd, no system python)")
    # relative name + stage cwd, the launch.cmd rule: no absolute path ever
    # crosses cmd's parser (paths with "&" break its quoting)
    r = subprocess.run(["cmd", "/c", "export.cmd", "--help"], cwd=STAGE,
                       env={**os.environ, "STUDIO_NO_BROWSER": "1"},
                       capture_output=True, text=True)
    if r.returncode != 0 or "export_campaign.py" not in (r.stdout + r.stderr):
        raise SystemExit(f"FAILED: export.cmd did not run on the bundled "
                         f"python (rc={r.returncode}): "
                         f"{(r.stdout + r.stderr)[-400:]}")
    print("  export.cmd ran on the bundled python (ticket 58)")
    step("smoke: the avtt companion rides the bundle (ticket 53)")
    if not (STAGE / "avtt-integration" / "LICENSE").is_file():
        raise SystemExit("FAILED: the avtt companion's LICENSE did not land "
                         "in the stage (the bundle ships license + source — "
                         "the settlemaker precedent)")
    run([py, str(STAGE / "avtt-integration" / "src" / "avtt" / "publish.py"),
         "--help"], stdout=subprocess.DEVNULL)
    print("  LICENSE present; publish.py runs on the bundled python")
    step("smoke: clean test artifacts out of the stage before packing")
    # the smoke boot ran with CAMPAIGN_DATA_ROOT pointed at the stage's
    # campaign-data/ (launch.cmd) — reset it wholesale to the seeded state
    shutil.rmtree(STAGE / "campaign-data", ignore_errors=True)
    (STAGE / "campaign-data" / "campaigns" / ".locks").mkdir(parents=True)
    if ARGS.campaigns:  # smoke traffic may have touched campaign dirs
        for camp in (REPO / "campaign-data" / "campaigns").iterdir():
            if camp.name != ".locks" and camp.is_dir():
                dst = STAGE / "campaign-data" / "campaigns" / camp.name
                shutil.rmtree(dst, ignore_errors=True)
                _copy_campaign_tree(camp, dst)


def smoke_app():
    """--app-payload-only smoke: no runtime to boot, so the gate is
    structural — the app payload must be exactly the bootable half of a
    full install (everything except runtime/, tools/, and the key)."""
    step("smoke (app payload): structural")
    for rel in ("VERSION", "llm.env.example", "studio/run.py",
                "studio/server.py", "launch.cmd", "install.cmd",
                "export.cmd", "update.cmd", "README.txt",
                "avtt-integration/LICENSE",
                "avtt-integration/src/avtt/publish.py",
                "docs/for-new-gms/TUTORIAL.md",
                "docs/for-new-gms/ATLAS.md"):
        if not (STAGE / rel).is_file():
            raise SystemExit(f"FAILED: app-payload stage missing {rel}")
    for rel in ("runtime", "dnd-mapping/tools", "llm.env"):
        if (STAGE / rel).exists():
            raise SystemExit(f"FAILED: app-payload stage carries {rel} — "
                             "runtimes and tools are their own packs and "
                             "an app payload never contains the key "
                             "(design doc §3)")
    (STAGE / "campaign-data" / "campaigns" / ".locks").mkdir(
        parents=True, exist_ok=True)
    print("  app stage structural: ok")


def verify_app_over_full(sevenzr, port, app_path):
    """Ticket 51, acceptance 1: an app payload laid over a full-exe
    install boots and serves, and the update-path result equals the
    full-install result — file tree compared.

    1. install.cmd (the script the exe runs) performs a full install
       into a scratch home; the chain is killed before snapshotting so
       runtime noise (logs) cannot masquerade as shipped bytes.
    2. The app payload extracted FRESH must equal the install's
       app-owned tree, byte for byte — the payload is the app surface,
       neither missing nor extra.
    3. The app payload extracted OVER the install, then booted: /,
       /tutorial, /atlas -> 200 — the update path serves."""
    step(f"verify: app payload over a full install (port {port})")
    tdir = WORK / "payload-test"
    kill_parked_chains(tdir)
    shutil.rmtree(tdir, onerror=_clear_readonly_and_retry)
    tdir.mkdir(parents=True, exist_ok=True)
    # CS_TEST_HOME for dev reruns, same affordance as the other verifies
    dest = Path(os.environ.get("CS_TEST_HOME") or str(tdir / "installed"))
    payload_dir = tdir / "payload"
    payload_dir.mkdir()
    run([sevenzr, "x", f"-o{payload_dir}", "-y", WORK / "payload.7z"],
        stdout=subprocess.DEVNULL)
    env = {**os.environ, "STUDIO_PORT": str(port), "STUDIO_NO_BROWSER": "1",
           "CAMPAIGN_STUDIO_HOME": str(dest)}
    install_out = (WORK / "payload-install.out").open("w")
    try:
        subprocess.run(["cmd", "/c", "install.cmd"], env=env,
                       cwd=payload_dir, stdout=install_out,
                       stderr=subprocess.STDOUT, check=False, timeout=900)
    finally:
        # a timeout kill takes only the direct child — the launch.cmd
        # chain install.cmd `start`ed is detached and must be reaped
        # HERE, before anything can fail past this point (the
        # parked-chain lesson that poisoned three builds, 140a60e).
        kill_parked_chains(tdir)
        if os.environ.get("CS_TEST_HOME"):
            kill_parked_chains(dest)
        kill_port(port)
        install_out.close()
    if not (dest / "VERSION").is_file():
        raise SystemExit("FAILED: install.cmd did not produce an install "
                         "for the app-payload equivalence check")

    def app_surface(root):
        out = {}
        for p in Path(root).rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            parts = rel.split("/")
            # excluded: the two once-shipped packs (the app payload
            # never carries them), the installer's own markers, and the
            # two write classes a BOOT creates at runtime — the data
            # root's rotating log (launch.cmd points CAMPAIGN_DATA_ROOT
            # at campaign-data/) and bytecode caches — so runtime noise
            # cannot flake the compare. Bytecode is not shipped bytes:
            # the plan's strip rules exclude it from the payload too.
            if rel.startswith("runtime/") \
                    or rel.startswith("dnd-mapping/tools/") \
                    or _is_key_file(rel) \
                    or rel in (".install-complete", "install-log.txt") \
                    or rel.startswith("campaign-data/logs/") \
                    or any(part == "__pycache__" or part.endswith(".pyc")
                           for part in parts):
                continue
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    fresh = tdir / "fresh"
    fresh.mkdir()
    with zipfile.ZipFile(app_path) as z:
        z.extractall(fresh)
    installed, carried = app_surface(dest), app_surface(fresh)
    if installed != carried:
        miss = sorted(carried - installed)[:5]
        extra = sorted(installed - carried)[:5]
        differ = sorted(k for k in installed.keys() & carried.keys()
                        if installed[k] != carried[k])[:5]
        raise SystemExit(f"FAILED: the app payload is not the install's "
                         f"app surface (missing {miss}, extra {extra}, "
                         f"differing {differ})")
    print(f"  file-tree compare: {len(installed)} app files, byte-identical")
    # lay the update path over the real install and boot it — extracted
    # the way update.cmd does it (zipfile on our side, Expand-Archive
    # on the friend's)
    with zipfile.ZipFile(app_path) as z:
        z.extractall(dest)
    boot_log = (WORK / "payload-boot.log").open("w")
    boot = subprocess.Popen(["cmd", "/c", "launch.cmd"], env=env, cwd=dest,
                            stdout=boot_log, stderr=subprocess.STDOUT)
    try:
        wait_http(f"http://127.0.0.1:{port}/", 600)
        wait_http(f"http://127.0.0.1:{port}/tutorial", 30)
        wait_http(f"http://127.0.0.1:{port}/atlas", 30)
        print("  app-over-full boot: /, /tutorial and /atlas -> 200")
    finally:
        kill_parked_chains(tdir)
        kill_port(port)
        if boot.poll() is None:
            boot.kill()
        boot_log.close()
    if kill_port(port):
        raise SystemExit(f"FAILED: port {port} still busy after kill")
    if ARGS.keep_work:
        print(f"  equivalence install kept at {dest}")
    else:
        shutil.rmtree(tdir, ignore_errors=True)


def kill_sfx_tree(proc, exe_name, port):
    """/T tree-kill on the stub takes the whole chain down — install.cmd,
    the `start`ed launch.cmd, the python server. Killing only the stub
    leaves launch.cmd parked at its final `pause` with its cwd inside
    the test install, which then can't be deleted (winerror 183 on the
    next verify run)."""
    if proc is not None and proc.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True)
    kill_port(port)
    subprocess.run(["taskkill", "/F", "/T", "/IM", exe_name],
                   capture_output=True)


def bundle_version():
    """The payload's VERSION STAMP — the first line only: the file is a
    multi-line block since ticket 52 (update.cmd parses the lines under
    it), and a filename cannot carry newlines."""
    try:
        return (STAGE / "VERSION").read_text(encoding="ascii") \
            .splitlines()[0].strip()
    except (OSError, IndexError):
        raise SystemExit(f"FAILED: {STAGE / 'VERSION'} is missing or "
                         "empty — the exe is named from it (build the "
                         "stage first, or --sfx-only on a kept "
                         "release/work)")


def pack(sevenzr):
    step("pack: payload.7z (LZMA)")
    payload = WORK / "payload.7z"
    payload.unlink(missing_ok=True)
    run([sevenzr, "a", "-t7z", "-mx=7", "-xr!__pycache__", "-xr!*.pyc",
         str(payload), "."], cwd=STAGE, stdout=subprocess.DEVNULL)
    print(f"  payload: {payload.stat().st_size // (1024 * 1024)} MB")
    return payload


def pack_payload(sevenzr, out_name, *args):
    """One payload archive from the stage (cwd=STAGE), same strip rules
    as the full pack. args are the include/exclude path spec."""
    out = DIST / out_name
    DIST.mkdir(exist_ok=True)
    out.unlink(missing_ok=True)
    run([sevenzr, "a", "-t7z", "-mx=7", "-xr!__pycache__", "-xr!*.pyc",
         str(out), *args], cwd=STAGE, stdout=subprocess.DEVNULL)
    print(f"  {out.name}: {out.stat().st_size // (1024 * 1024)} MB")
    return out


def app_pack_name():
    # .zip, not .7z (ticket 52): the friend's machine extracts the app
    # payload with native tooling (Expand-Archive) — the updater never
    # needs 7-Zip. runtime/tools stay .7z: nothing on the target opens
    # those.
    return f"CampaignStudio-app-{bundle_version()}.zip"


def pack_app_zip():
    """The app payload as a deterministic ZIP of exactly plan['app']:
    sorted paths, fixed timestamps — the same stage zips to the same
    bytes, and the post-pack self-check lists it through the same
    zipfile module that wrote it."""
    out = DIST / app_pack_name()
    DIST.mkdir(exist_ok=True)
    out.unlink(missing_ok=True)
    files = sorted(payload_plan(stage_files())["app"])
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=9) as z:
        for rel in files:
            info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, (STAGE / rel).read_bytes())
    print(f"  {out.name}: {out.stat().st_size // (1024 * 1024)} MB")
    return out


def list_zip_files(archive):
    with zipfile.ZipFile(archive) as z:
        return {n.replace("\\", "/") for n in z.namelist()
                if not n.endswith("/")}


def list_payload_files(sevenzr, archive):
    """The FILE entries of a packed payload as /-separated relative
    paths (-slt listing; directory entries and the archive's own line
    are dropped). 7z prints names in the console codepage — capture
    bytes and decode lossily, so an exotic stage name fails the
    set-compare LOUDLY as a mismatch instead of crashing the parse
    with a decode error."""
    r = run([sevenzr, "l", "-slt", str(archive)], capture_output=True)
    files, cur = set(), None
    for ln in r.stdout.decode("utf-8", errors="replace").splitlines():
        if ln.startswith("Path = "):
            cur = ln[len("Path = "):].strip()
        elif ln.startswith("Attributes = ") and cur is not None:
            attrs = ln[len("Attributes = "):].strip()
            if "D" not in attrs and not Path(cur).is_absolute() \
                    and cur != archive.name:
                files.add(cur.replace("\\", "/"))
            cur = None
    return files


def verify_payload_sets(sevenzr, packs, app_only):
    """The post-pack self-check (ticket 51's 'deterministically'): each
    packed payload must carry exactly the files the plan assigns it —
    no gap, no overlap, no stray file — and in a full build the exe's
    payload.7z must be the union of the three. Reads the SAME plan the
    packs were built from, so a packer bug cannot pass silently."""
    step("verify: packed payloads match the plan (disjoint, total, no strays)")
    plan = payload_plan(stage_files())
    packed = {}
    for kind, path in packs.items():
        if str(path).endswith(".zip"):
            packed[kind] = list_zip_files(path)
        else:
            packed[kind] = list_payload_files(sevenzr, path)
    for kind, got in packed.items():
        if kind == "app" and any(_is_key_file(p) for p in got):
            raise SystemExit("FAILED: app payload carries a live llm.env key")
        want = plan[kind]
        if got != want:
            miss, extra = sorted(want - got)[:5], sorted(got - want)[:5]
            raise SystemExit(f"FAILED: the {kind} payload does not match "
                             f"the plan (missing {miss}, unexpected "
                             f"{extra})")
        print(f"  {kind}: {len(got)} files, exact")
    if not app_only:
        union = set().union(*packed.values())
        full = list_payload_files(sevenzr, WORK / "payload.7z")
        expected_union = {p for p in full if not _is_key_file(p)}
        if union != expected_union:
            miss = sorted(union - expected_union)[:5]
            extra = sorted(expected_union - union)[:5]
            raise SystemExit(f"FAILED: payload.7z (minus live llm.env) is not "
                             f"the union of the three payloads (missing "
                             f"{miss}, extra {extra})")
        print(f"  full payload.7z == union of the three "
              f"({len(expected_union)} files)")


AS_INVOKER_MANIFEST = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security>
      <requestedPrivileges xmlns="urn:schemas-microsoft-com:asm.v3">
        <requestedExecutionLevel level="asInvoker" uiAccess="false"/>
      </requestedPrivileges>
    </security>
  </trustInfo>
</assembly>
"""


def embed_as_invoker_manifest(image):
    """The 7zSD stub is a 32-bit exe with no manifest, so UAC's Installer
    Detection heuristic elevates it (double-click would show a UAC prompt).
    Any embedded manifest disables the heuristic — add an explicit
    asInvoker one (RT_MANIFEST, id 1). MUST run on the bare module, before
    the 7z payload is appended: the resource updater rewrites the image
    and silently drops any overlay (which is where the payload lives)."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.BeginUpdateResourceW.restype = ctypes.c_void_p
    k32.BeginUpdateResourceW.argtypes = [ctypes.c_wchar_p, ctypes.c_bool]
    k32.UpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_void_p, ctypes.c_ushort,
                                    ctypes.c_char_p, ctypes.c_uint]
    k32.EndUpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_bool]
    h = k32.BeginUpdateResourceW(str(image), False)
    if not h:
        raise OSError(ctypes.get_last_error(), "BeginUpdateResourceW")
    data = AS_INVOKER_MANIFEST.encode("utf-8")
    if not k32.UpdateResourceW(h, ctypes.c_void_p(24), ctypes.c_void_p(1),
                               0, data, len(data)):
        k32.EndUpdateResourceW(h, True)
        raise OSError(ctypes.get_last_error(), "UpdateResourceW")
    if not k32.EndUpdateResourceW(h, False):
        raise OSError(ctypes.get_last_error(), "EndUpdateResourceW")


def make_sfx(payload, sfx_module):
    step("sfx: concatenate module + config + payload")
    config = (
        ";!@Install@!UTF-8!\r\n"
        f'Title="Campaign Studio {APP_VERSION}"\r\n'
        # Bare filename: the module prefixes RunProgram with ".\" and runs
        # it with cwd set to the extraction dir, so "cmd /c ..." would seek
        # an exe named "cmd" in the temp dir. CreateProcess routes a .cmd
        # through the command interpreter on its own.
        'RunProgram="install.cmd"\r\n'
        ";!@InstallEnd@!\r\n"
    )
    DIST.mkdir(exist_ok=True)
    # "setup" in the filename triggers UAC's Installer Detection heuristic
    # (32-bit exe without a manifest) — keep every such word out of the
    # name. The FULL VERSION stamp (not just APP_VERSION — ticket 57) so
    # every build ships under its own, self-describing filename.
    exe = DIST / f"CampaignStudio-{bundle_version()}.exe"
    exe.write_bytes(sfx_module.read_bytes()
                    + config.encode("utf-8-sig") + payload.read_bytes())
    # the friend-facing sidecar (ticket 68): the SmartScreen/AV guidance
    # must reach the friend BEFORE the first double-click, and README.txt
    # — which carries it today — travels inside the payload the exe
    # extracts, i.e. inside the file the friend cannot open yet.
    shutil.copy2(TEMPLATES / "BEFORE-YOU-RUN.txt", DIST / "BEFORE-YOU-RUN.txt")
    print(f"  {exe.name}: {exe.stat().st_size // (1024 * 1024)} MB")
    return exe


def verify_sfx(exe, port):
    """Two passes against the real exe: install + boot, then a second run
    that must take the already-installed fast path (a sentinel file at the
    install root proves robocopy /MIR never ran again)."""
    step(f"verify: run the setup exe (install pass) on port {port}")
    tdir = WORK / "sfx-test"
    kill_parked_chains(tdir)
    shutil.rmtree(tdir, onerror=_clear_readonly_and_retry)
    tdir.mkdir(parents=True, exist_ok=True)
    exe2 = tdir / exe.name
    shutil.copy2(exe, exe2)
    # CS_TEST_HOME lets the verify run against an install home with a
    # "normal" (&-free, but the repo path itself contains &) spelling.
    dest = Path(os.environ.get("CS_TEST_HOME") or str(tdir / "installed"))
    env = {**os.environ, "STUDIO_PORT": str(port), "STUDIO_NO_BROWSER": "1",
           "CAMPAIGN_STUDIO_HOME": str(dest)}

    def kill_all(sfx_proc):
        kill_sfx_tree(sfx_proc, exe.name, port)

    proc = subprocess.Popen([str(exe2)], env=env, cwd=tdir)
    try:
        deadline = time.monotonic() + 1200
        while not (dest / "VERSION").exists():
            if time.monotonic() > deadline or proc.poll() is not None:
                raise SystemExit("FAILED: the setup exe never installed the app")
            time.sleep(2)
        print(f"  installed into {dest}")
        wait_http(f"http://127.0.0.1:{port}/", 600)
        wait_http(f"http://127.0.0.1:{port}/tutorial", 30)
        wait_http(f"http://127.0.0.1:{port}/atlas", 30)
        if not (dest / "studio" / "run.py").exists():
            raise SystemExit("FAILED: bundle contents did not land in the install home")
        print("  install pass: /, /tutorial and /atlas -> 200")
    finally:
        kill_all(proc)

    step("verify: second run of the exe (already-installed fast path)")
    sentinel = dest / "sentinel.txt"
    sentinel.write_text("delete-me-if-you-must", encoding="ascii")
    proc = subprocess.Popen([str(exe2)], env=env, cwd=tdir)
    try:
        wait_http(f"http://127.0.0.1:{port}/", 300)
        if not sentinel.exists():
            raise SystemExit("FAILED: second run re-copied the payload "
                             "(fast path not taken)")
        print("  fast path: server up, payload copy skipped")
    finally:
        kill_all(proc)

    if ARGS.keep_work:
        print(f"  installed copy kept at {dest}")
    else:
        shutil.rmtree(tdir, ignore_errors=True)


def verify_update(exe, sevenzr, port):
    """Cross-version update leg (ticket 57). The exe a friend already
    owns, run again over an OLDER install, is the update path — and it
    used to break its own promises: llm.env clobbered, a half-dead
    mirror fast-pathed over forever, a running studio mirrored anyway.
    Three legs, all inside the release smoke:

    1. The real exe over a synthesized older install (old VERSION stamp,
       a rotated llm.env, a campaign marker): the key file must survive
       byte-for-byte, the campaign data intact, VERSION advanced.
    2. With that install's studio RUNNING: install.cmd must refuse
       (exit 1) before mirroring anything.
    3. A forced robocopy failure (a share-none handle on a deep file the
       mirror must overwrite): no completion stamp is written, and the
       next run re-mirrors even though VERSION already matches — no
       stamp, no fast path.

    Legs 2 and 3 run install.cmd directly from the extracted payload —
    the exact script the exe runs, without paying another temp
    extraction."""
    step(f"verify: cross-version update over an older install (port {port})")
    tdir = WORK / "update-test"
    kill_parked_chains(tdir)
    shutil.rmtree(tdir, onerror=_clear_readonly_and_retry)
    tdir.mkdir(parents=True, exist_ok=True)
    dest = Path(os.environ.get("CS_TEST_HOME") or str(tdir / "installed"))
    new_version = bundle_version()
    old_version = re.sub(r"\+\d{14}\+", "+00000000000000+", new_version)
    if old_version == new_version:
        raise SystemExit("FAILED: could not synthesize an older VERSION "
                         f"from {new_version!r}")

    def dest_version():
        try:
            return (dest / "VERSION").read_text(encoding="ascii") \
                .splitlines()[0].strip()
        except (OSError, IndexError):
            return ""

    def stamp_line():
        """The completion stamp's stamp line — the file is a byte-copy
        of the payload's multi-line VERSION since ticket 52."""
        try:
            return (dest / ".install-complete") \
                .read_text(encoding="ascii").splitlines()[0].strip()
        except (OSError, IndexError):
            return ""

    def install_log():
        log = dest / "install-log.txt"
        return log.read_text(encoding="utf-8", errors="replace") \
            if log.exists() else ""

    # A synthesized previous install: completed (old stamp present), with
    # a key the friend rotated and a campaign that must survive.
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "VERSION").write_text(old_version, encoding="ascii")
    (dest / ".install-complete").write_text(old_version, encoding="ascii")
    rotated = ("LLM_BASE_URL=http://127.0.0.1:1/v1\r\n"
               "LLM_API_KEY=rotated-by-the-friend-ticket-57\r\n"
               "LLM_MODEL=rotated-model\r\n").encode("utf-8")
    # bytes on both ends: text-mode write/read would translate the \r\n
    # and the comparison would lie about byte-for-byte survival
    (dest / "llm.env").write_bytes(rotated)
    campaign = dest / "campaign-data" / "campaigns" / "kept-campaign"
    campaign.mkdir(parents=True)
    (campaign / "campaign.yaml").write_text("name: kept-campaign\n",
                                            encoding="utf-8")
    env = {**os.environ, "STUDIO_PORT": str(port), "STUDIO_NO_BROWSER": "1",
           "CAMPAIGN_STUDIO_HOME": str(dest)}

    # leg 1: the real exe updates the older install in place.
    exe2 = tdir / exe.name
    shutil.copy2(exe, exe2)
    proc = subprocess.Popen([str(exe2)], env=env, cwd=tdir)
    try:
        deadline = time.monotonic() + 1200
        while dest_version() != new_version:
            if time.monotonic() > deadline or proc.poll() is not None:
                raise SystemExit(f"FAILED: the exe never updated the older "
                                 f"install (VERSION is {dest_version()!r})")
            time.sleep(2)
        wait_http(f"http://127.0.0.1:{port}/", 600)
        wait_http(f"http://127.0.0.1:{port}/tutorial", 30)
        wait_http(f"http://127.0.0.1:{port}/atlas", 30)
        if (dest / "llm.env").read_bytes() != rotated:
            raise SystemExit("FAILED: the update clobbered the installed "
                             "llm.env (the friend's rotated key is gone)")
        if not (campaign / "campaign.yaml").is_file():
            raise SystemExit("FAILED: the update destroyed campaign data")
        if dest_version() != new_version or stamp_line() != new_version:
            raise SystemExit("FAILED: the update did not complete "
                             "(VERSION/stamp not advanced)")
        print("  update pass: llm.env + campaigns preserved, VERSION advanced")
    finally:
        kill_sfx_tree(proc, exe.name, port)

    # legs 2 and 3 run install.cmd straight from the payload — the same
    # script the SFX extracted and ran in leg 1.
    payload_dir = tdir / "payload"
    payload_dir.mkdir()
    run([sevenzr, "x", f"-o{payload_dir}", "-y", WORK / "payload.7z"],
        stdout=subprocess.DEVNULL)
    # install.cmd's stdout goes to a FILE, never a pipe: the launch.cmd
    # chain it `start`s inherits the handle, and a pipe would make this
    # run() wait for that (parked or server-running) chain forever.
    install_out = (WORK / "update-install.out").open("w")

    def run_install_cmd():
        return subprocess.run(["cmd", "/c", "install.cmd"], env=env,
                              cwd=payload_dir, stdout=install_out,
                              stderr=subprocess.STDOUT, check=False,
                              timeout=900).returncode

    # leg 2: a running studio must stop the update BEFORE any mirroring.
    boot_log = (WORK / "update-boot.log").open("w")
    boot = subprocess.Popen(["cmd", "/c", "launch.cmd"], env=env, cwd=dest,
                            stdout=boot_log, stderr=subprocess.STDOUT)
    try:
        wait_http(f"http://127.0.0.1:{port}/", 600)
        sentinel = dest / "refusal-sentinel.txt"
        sentinel.write_text("a running studio must stop the mirror",
                            encoding="ascii")
        rc = run_install_cmd()
        if rc != 1:
            raise SystemExit(f"FAILED: install.cmd over a running studio "
                             f"exited {rc}, expected refusal (1)")
        if not sentinel.exists() or dest_version() != new_version:
            raise SystemExit("FAILED: the refused run still mirrored")
        if "refused" not in install_log():
            raise SystemExit("FAILED: the refusal was not logged")
        print("  refusal pass: exit 1 before mirroring, install untouched")
    finally:
        kill_sfx_tree(boot, exe.name, port)
        boot_log.close()

    # leg 3: a forced robocopy failure must leave no completion stamp, so
    # the NEXT run re-mirrors instead of fast-pathing over the wreckage.
    # Start from the state a dead mirror leaves (no stamp — the in-flight
    # /MIR had already deleted it as an extra file); the share-none handle
    # is the same "file in use" robocopy dies on when a studio was running
    # mid-mirror, and the aged bytes force the copy.
    import ctypes
    (dest / ".install-complete").unlink(missing_ok=True)
    aged = dest / "studio" / "server.py"
    aged.write_text("# aged by the verify to force the copy\n"
                    + aged.read_text(encoding="utf-8"), encoding="utf-8")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
    ]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    invalid_handle = ctypes.c_void_p(-1).value
    handle = k32.CreateFileW(str(aged), 0xC0000000, 0, None, 3, 0, None)
    if handle in (None, 0, invalid_handle):
        raise SystemExit(
            f"FAILED: CreateFileW could not lock {aged} "
            f"(winerror {ctypes.get_last_error()})")
    try:
        run_install_cmd()  # "Trying to start anyway" + a booting server
    finally:
        k32.CloseHandle(handle)
    wait_http(f"http://127.0.0.1:{port}/", 300)   # it half-started anyway
    kill_sfx_tree(None, exe.name, port)
    exits = [int(m) for m in re.findall(r"robocopy exit (\d+)", install_log())]
    if not exits or exits[-1] < 8:
        raise SystemExit(f"FAILED: the forced lock did not fail the mirror "
                         f"(last robocopy exits {exits[-3:]})")
    if stamp_line() == new_version:
        raise SystemExit("FAILED: a failed mirror wrote the completion stamp")
    # The frankeninstall trap: VERSION may already say the new payload (the
    # real partial mirrors copied it early), but the stamp does not — the
    # next run must MIRROR anyway, not fast-path.
    shutil.copy2(payload_dir / "VERSION", dest / "VERSION")
    sentinel = dest / "re-mirror-sentinel.txt"
    sentinel.write_text("no stamp means the mirror must run again",
                        encoding="ascii")
    run_install_cmd()
    wait_http(f"http://127.0.0.1:{port}/", 300)
    kill_sfx_tree(None, exe.name, port)
    if sentinel.exists():
        raise SystemExit("FAILED: no completion stamp still took the fast "
                         "path (the sentinel survived)")
    if stamp_line() != new_version:
        raise SystemExit("FAILED: the recovery mirror did not write its "
                         "completion stamp")
    if aged.read_text(encoding="utf-8") != \
            (payload_dir / "studio" / "server.py").read_text(encoding="utf-8"):
        raise SystemExit("FAILED: the recovery mirror did not restore the "
                         "aged file")
    print("  failed-mirror pass: no stamp -> re-mirror, not the fast path")
    install_out.close()

    if ARGS.keep_work:
        print(f"  updated copy kept at {dest}")
    else:
        shutil.rmtree(tdir, ignore_errors=True)


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-key", action="store_true",
                    help="do not bake the LLM key into the bundle")
    ap.add_argument("--no-smoke", action="store_true",
                    help="skip the boot smoke tests (not recommended)")
    ap.add_argument("--campaigns", action="store_true",
                    help="copy your campaign-data/campaigns/ into the "
                         "bundle (empty by default)")
    ap.add_argument("--keep-work", action="store_true",
                    help="keep release/work (stage, payload, sfx test copy)")
    ap.add_argument("--sfx-only", action="store_true",
                    help="reuse release/work/payload.7z; redo only the sfx "
                         "step + verification (for iterating on the sfx "
                         "layer); warns when tracked templates are newer "
                         "than the cached payload")
    ap.add_argument("--release", metavar="TAG", default=None,
                    help="stamp this build as release TAG (e.g. v0.1.1) — "
                         "what update.cmd compares against the latest "
                         "release; defaults to GITHUB_REF_NAME on CI, "
                         "'local' otherwise")
    ap.add_argument("--app-payload-only", action="store_true",
                    help="build only the app payload (the CI release job, "
                         "ticket 51): no runtimes, no tools, no exe, and "
                         "never a key")
    ARGS = ap.parse_args()

    CACHE.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    if ARGS.app_payload_only:
        if ARGS.sfx_only or ARGS.campaigns or ARGS.no_key:
            raise SystemExit("--app-payload-only conflicts with "
                             "--sfx-only/--campaigns/--no-key: there is no "
                             "sfx to reuse, and an app payload never "
                             "carries campaigns or a key")
        sevenzr, _, _ = ensure_cache(full=False)
        ensure_companion()
        build_stage(None)
        if not ARGS.no_smoke:
            smoke_app()
        app = pack_app_zip()
        verify_payload_sets(sevenzr, {"app": app}, app_only=True)
        step("done")
        h = hashlib.sha256(app.read_bytes()).hexdigest()
        print(f"  {app}")
        print(f"  size: {app.stat().st_size / (1024 * 1024):.1f} MB")
        print(f"  sha256: {h}")
        if not ARGS.keep_work:
            shutil.rmtree(WORK, ignore_errors=True)
        return

    sevenzr, sfx_module, node_zip = ensure_cache()
    packs = {}
    if ARGS.sfx_only:
        payload = WORK / "payload.7z"
        if not payload.exists():
            raise SystemExit("--sfx-only: release/work/payload.7z not found")
        # the cached payload predates any template edited after it was
        # packed — warn LOUDLY (ticket 68): the whole point of the sfx
        # loop is iterating on these files, and the verify passes stay
        # green over a payload that does not contain the edit.
        stale = stale_templates(payload)
        if stale:
            print("!" * 66, flush=True)
            print("WARNING: --sfx-only reuses the cached payload.7z, but "
                  "these tracked")
            print("templates are NEWER than it — this exe is built WITHOUT "
                  "them, and")
            print("its verify passes will not test them:")
            for name in stale:
                print(f"    {TEMPLATES / name}")
            print("Run a full build (drop --sfx-only) to pick the edits up.")
            print("!" * 66, flush=True)
    else:
        ensure_companion()
        build_stage(node_zip)
        if not ARGS.no_smoke:
            smoke(PORT_STAGE)
        payload = pack(sevenzr)
    exe = make_sfx(payload, sfx_module)
    if not ARGS.no_smoke:
        verify_sfx(exe, PORT_SFX)
        verify_update(exe, sevenzr, PORT_UPDATE)

    # the split payloads (ticket 51): same stage, three targets — the
    # app payload is what an update delivers; runtime + tools ship once
    # per pin change. --sfx-only skips them: that loop iterates on the
    # exe layer over a cached payload, and stale payloads must not be
    # re-shipped as release assets.
    if not ARGS.sfx_only:
        packs["app"] = pack_app_zip()
        packs["runtime"] = pack_payload(
            sevenzr,
            f"CampaignStudio-runtime-py{PY_VERSION}-node-{NODE_VERSION}.7z",
            "runtime")
        if (STAGE / "dnd-mapping" / "tools").is_dir():
            packs["tools"] = pack_payload(
                sevenzr, f"CampaignStudio-tools-{TOOLS_REV}.7z",
                "dnd-mapping/tools")
        else:
            print("!" * 66)
            print("WARNING: the stage has no dnd-mapping/tools — the exe "
                  "ships without")
            print("the FMG tool tree and NO tools pack is emitted. Build "
                  "on a machine")
            print("that ran setup-tools.py, or the maps features break on "
                  "the target.")
            print("!" * 66)
        verify_payload_sets(sevenzr, packs, app_only=False)
        if not ARGS.no_smoke:
            verify_app_over_full(sevenzr, PORT_PAYLOAD, packs["app"])

    step("done")
    h = hashlib.sha256(exe.read_bytes()).hexdigest()
    print(f"  {exe}")
    print(f"  size: {exe.stat().st_size / (1024 * 1024):.0f} MB  "
          f"sha256: {h[:16]}…")
    for p in sorted(packs.values(), key=lambda p: p.name):
        print(f"  payload: {p.name}  "
              f"({p.stat().st_size / (1024 * 1024):.1f} MB)")
    # the share message names BOTH files (ticket 68): the sidecar is the
    # only thing that reaches the friend before the first double-click.
    print(f"  share BOTH files: {exe.name} + BEFORE-YOU-RUN.txt (beside it "
          "— the friend reads it before the first double-click)")
    if not ARGS.keep_work:
        shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    main()

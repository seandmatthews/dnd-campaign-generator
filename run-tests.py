#!/usr/bin/env python3
"""Run the Campaign Studio test tiers from the repo root.

  python run-tests.py          fast tier: agentic-simulator, verification,
                               studio unit tests (seconds; engines mocked)
  python run-tests.py --all    fast tier + the integration tier: real engine
                               CLIs, real bytes, temp dirs (studio/tests,
                               marked `integration`)

Stdlib only. Every engine invocation is list-form args with cwd set
explicitly — nothing ever goes through a shell (a rule kept from when
the parent path contained `&`). Output streams live; each suite gets a summary line and the final
table; the run exits nonzero if any suite failed.
"""

import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# The fast tier. verification/tests is a zero-dependency direct-run script
# (no test_ functions for pytest to collect), so it runs via its documented
# runner: python verification/tests/test_check.py. JS unit suites under
# studio/tests/js/test_*.cjs are auto-discovered at run time (ticket 75) and
# any skipped suite is surfaced in the summary table.
BASE_FAST_SUITES = [
    ("agentic-simulator",
     [sys.executable, "-m", "pytest", "agentic-simulator/tests", "-q"]),
    ("verification", [sys.executable, "verification/tests/test_check.py"]),
    ("dnd-mapping", [sys.executable, "dnd-mapping/tests/test_import_fmg.py"]),
    ("dnd-mapping-battlemap", [sys.executable, "dnd-mapping/tests/test_battlemap.py"]),
    ("dnd-mapping-provenance", [sys.executable, "dnd-mapping/tests/test_provenance.py"]),
    ("dnd-mapping-uvtt-contract",
     [sys.executable, "dnd-mapping/tests/test_uvtt_contract.py"]),
    ("studio", [sys.executable, "-m", "pytest", "studio/tests", "-q"]),
]

# The integration tier: real engines behind studio/engines.py's wrappers.
# -m integration overrides the studio/pytest.ini addopts (-m "not integration").
INTEGRATION = ("integration",
               [sys.executable, "-m", "pytest", "studio/tests",
                "-m", "integration", "-q"])

# What the integration tier needs that git does not carry (tools/ is
# gitignored; the campaign files it used to list are gone — the tier builds
# its own throwaway data root from tracked fixtures, ticket 91): without
# these it error-spams instead of skipping.
INTEGRATION_NEEDS = [
    ROOT / "dnd-mapping" / "tools" / "Fantasy-Map-Generator",
    ROOT / "dnd-mapping" / "tools" / "settlemaker" / "dist" / "index.js",
]


def discover_js_suites(node, root=ROOT):
    """Auto-discover every studio/tests/js/test_*.cjs file (sorted) so newly
    added JS tests are always picked up by run-tests.py (ticket 75)."""
    js_dir = Path(root) / "studio" / "tests" / "js"
    suites = []
    if not js_dir.is_dir():
        return suites
    for path in sorted(js_dir.glob("test_*.cjs")):
        slug = path.stem
        if slug.startswith("test_"):
            slug = slug[len("test_"):]
        name = "studio-js-" + slug.replace("_", "-")
        rel = path.relative_to(root).as_posix()
        suites.append((name, [node, rel]))
    return suites


def build_suite_plan(all_tiers=False, node=..., root=ROOT,
                     integration_needs=None):
    """Return (suites, skipped, tier_label) without side effects or printing
    at import time."""
    if node is ...:
        node = shutil.which("node")
    root = Path(root)
    suites = list(BASE_FAST_SUITES)
    skipped = []
    if node:
        suites.extend(discover_js_suites(node, root=root))
        e2e_cli = (root / "studio" / "tests" / "e2e" / "node_modules"
                   / "@playwright" / "test" / "cli.js")
        if e2e_cli.is_file():
            suites.append(
                ("studio-e2e",
                 [node, e2e_cli.relative_to(root).as_posix(), "test",
                  "--config=studio/tests/e2e/playwright.config.ts"]))
        else:
            skipped.append((
                "studio-e2e",
                "studio/tests/e2e has no node_modules "
                "(run: cd studio/tests/e2e && npm install "
                "&& npx playwright install chromium)"))
    else:
        skipped.append(("studio-js", "node not found on PATH"))
        skipped.append(("studio-e2e", "node not found on PATH"))

    tier = "fast"
    if all_tiers:
        needs = INTEGRATION_NEEDS if integration_needs is None else integration_needs
        missing = [p for p in needs if not Path(p).exists()]
        if missing:
            skipped.append((
                "integration",
                "missing gitignored prerequisites: "
                + ", ".join(str(p) for p in missing)))
        else:
            suites.append(INTEGRATION)
            tier = "fast + integration"
    return suites, skipped, tier


# Keep FAST_SUITES exported for any callers/tests that inspect it, populated
# cleanly without printing at import time.
FAST_SUITES, _IMPORT_SKIPPED, _ = build_suite_plan(all_tiers=False)


def run_suite(name, cmd):
    print(f"\n=== {name} ===  ({' '.join(cmd)})", flush=True)
    start = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(ROOT))  # stdio streams live
    secs = time.monotonic() - start
    ok = proc.returncode == 0
    print(f"--- {name}: {'PASS' if ok else 'FAIL (rc=%d)' % proc.returncode}"
          f" in {secs:.1f}s", flush=True)
    return name, ok, secs


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    all_tiers = "--all" in args
    unknown = [a for a in args if a != "--all"]
    if unknown:
        print(f"usage: python run-tests.py [--all]  (unknown args: {unknown})")
        return 2

    suites, skipped, tier = build_suite_plan(all_tiers=all_tiers)
    print(f"run-tests.py: {len(suites)} suite(s), {len(skipped)} skipped, "
          f"{tier} tier, root {ROOT}")

    results = [run_suite(name, cmd) for name, cmd in suites]

    all_names = [name for name, _, _ in results] + [name for name, _ in skipped]
    width = max((len(n) for n in all_names), default=10)
    print("\n=== summary ===")
    for name, ok, secs in results:
        print(f"  {name:<{width}}  {'PASS' if ok else 'FAIL'}  {secs:6.1f}s")
    for name, reason in skipped:
        print(f"  {name:<{width}}  SKIP  ({reason})")
    failed = [name for name, ok, _ in results if not ok]
    if failed:
        print(f"FAILED suites: {', '.join(failed)}")
        return 1
    if skipped:
        print(f"all {len(results)} run suite(s) passed "
              f"({len(skipped)} skipped)")
    else:
        print("all suites passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

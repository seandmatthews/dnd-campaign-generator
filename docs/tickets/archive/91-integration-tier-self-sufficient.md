# 91 — Integration tier: self-sufficient from tracked files

**Status:** completed (2026-12-20)
**Priority:** P2 (the only tests proving the studio's engine argv and the
engines' output shapes agree ran nowhere)
**Area:** `studio/tests/test_integration.py`, `run-tests.py`,
`studio/tests/test_integration_tier.py` (new)
**Found by:** coverage review after tickets 83/84/87 changed engine CLIs,
2026-12-20

## Problem

The integration tier (real engine CLIs, the subprocesses behind
`studio/engines.py`'s wrappers) could not run anywhere:

- Its module guard (`studio/tests/test_integration.py`, pre-change NEEDS
  list + `pytest.mark.skipif`, old lines 53–66) required a hand-made,
  git-ignored campaign at `campaign-data/campaigns/ruravaqan/simulation/
  state.yaml`, and `run-tests.py`'s INTEGRATION_NEEDS (old lines 50–55)
  listed the same path. campaign-data was wiped on the maintainer's
  machine by user ruling (2026-10-05, "no sample campaign needed");
  `campaign-data/campaigns/` now holds only `ember-coast`. Net effect:
  `run-tests.py --all` prints `integration SKIP (missing gitignored
  prerequisites: ...ruravaqan...state.yaml...)` — the tier has not run
  since the wipe, while tickets 83 (`a07101d`), 84 (`081a923`) and 87
  (`33e21b7`) changed engine CLIs and formats underneath it.
- CI excludes the tier by design (`.github/workflows/ci.yml` lines 26–30:
  "The integration tier needs the ignored tools/ tree ... and stays
  local"), so nothing backfilled the gap.
- The tier also wrote into the REAL data root: its `engine_state` fixture
  (old lines 80–90) copied campaign state into
  `campaign-data/engine-home/state.yaml` (with a `.bak`) — the shared
  engine home every campaign uses.

So the only tests that pin the studio↔engine seams (why/views/tick argv
and output shapes, gen-city artifacts, import_fmg's summary-line contract,
the battlemap chain, FMG headless dumps, check.py findings) ran nowhere.

## Proposal

1. Make the tier self-sufficient from files git carries: a session-scoped
   fixture builds a throwaway data root under pytest's tmp — the
   ruravaqan state from the tracked `agentic-simulator/tests/fixtures/
   ruravaqan-state.yaml`; the sample world's `source.json` /
   `geography.yaml` from tracked `dnd-mapping/worlds/` data (import_fmg's
   documented accepted formats: a `.map` save or a "full" JSON export) or
   generated once per session by the real tools.
2. Every subprocess gets exactly the environment the studio hands its
   engines (`studio/engines.py` `_run`: CAMPAIGN_DATA_ROOT locates the
   engine home, chronicle, replay dir, battlemap sites, import scratch),
   pointed at the throwaway root, so nothing is ever written under the
   repo's real `campaign-data/`.
3. `run-tests.py`: INTEGRATION_NEEDS keeps the two tools paths and drops
   the campaign paths.
4. Expect drift once the tests actually run: fix the test where an engine
   changed intentionally; fix a small seam break; xfail(strict=True) +
   its own ticket for anything larger.

## Acceptance criteria

- [x] `run-tests.py --all` in a tree that has the tools RUNS the
  integration tier (no SKIP line) and every test passes — summary lines
  in Implementation notes. Pinned by the run itself.
- [x] INTEGRATION_NEEDS names no campaign file — pinned by
  `studio/tests/test_integration_tier.py::
  test_integration_needs_names_only_tools`.
- [x] The tier writes nothing under a real campaign-data/ — pinned by
  `studio/tests/test_integration_tier.py::
  test_integration_env_points_engines_at_throwaway_root` (the env handed
  to every subprocess points CAMPAIGN_DATA_ROOT at the throwaway root,
  caller env merging over it exactly as `engines._run` does); plus a
  post-run check of the worktree (see Implementation notes).
- [x] Every drift item found is listed with its disposition (fixed /
  xfail + why / needs a ticket).

## Implementation notes (2026-12-20)

Landed in this commit (one commit: tests, harness change, the new pin
file, and this ticket's flip + archive move).

`run-tests.py --all` from the worktree root (tools built by
`setup-tools.py`, FMG 1.153.1 + settlemaker 3.0.1):

    --- integration: PASS in 16.3s
    ...
      integration          PASS   16.3s
    all 18 run suite(s) passed

(`pytest studio/tests -m integration -q`: **12 passed**; the whole
`--all` run: 18 suites PASS, 1 skipped — studio-e2e, expected in a
worktree: no e2e node_modules. Fast-tier totals unchanged.)

How it landed:

- `data_root` (session-scoped, autouse in the tier module) builds the
  throwaway root under pytest's tmp_path_factory: the ruravaqan state at
  `campaigns/ruravaqan/simulation/state.yaml` (canon; the copy-in source,
  mirroring the router's D4 flow) and the sample world at
  `campaigns/sample/world/{source.json,geography.yaml}`.
- The world pair is `worlds/raw/candidate-5-full.json` + `worlds/
  candidates/bouieland-1204.yaml` — seed-matched (137451204, Bouieland),
  and candidate-5-full.json is the repo's pinned full-JSON test dump, the
  format import_fmg's docstring accepts. Its port burgs (Uquedomin et
  al.) resolve in the dump by construction; gen-city verified against it.
- `engine_env()` mirrors `engines._run`'s env contract; `run()` builds
  every subprocess env through it. The three CAMPAIGN_DATA_ROOT-override
  tests still pass their own root, which merges over the default exactly
  as the studio merges caller env.
- INTEGRATION_NEEDS keeps only the two tools paths (run-tests.py).

Drift found and dispositions:

1. **why/views argv (fixed — test updated).** The routers no longer rely
   on the engine-home copy-in for these: `post_why`/`get_view` pass
   `--state <campaign state>` (no copy-in, no engine lock) since a188ff6
   (place-centered campaign view). The tier pinned the pre-`--state`
   argv. The engine CLIs accept both shapes, so this was tier drift, not
   a seam break; the tests now run the routers' verbatim argv. The
   human-mode why test stays (no longer router argv itself): it pins
   that `--json` is an addition, not a replacement — the router's 404
   path greps the human "no recorded event" line.
2. **env-override import test's tracked-dir assertion (fixed — test
   updated, not an engine break).** Its `assert not (dnd-mapping/worlds/
   candidates/<candidate>).exists()` collided with the chosen fixture
   world: `bouieland-1204.yaml` IS a tracked curated candidate (written
   by git, not by the import). The ticket-35 contract is "the tracked
   half stays put", so the pin is now a before/after content snapshot of
   `worlds/candidates/*.yaml` — no file appears or changes.
3. **No other drift.** why `--json` shape, views YAML shape, tick inspect
   read-only, check.py structural rules, gen-city artifacts + harbour
   param, import_fmg summary-line regex + drop dir, the full battlemap
   chain (sharp rasterize, closed-portal UVTT content, cell resolution),
   FMG headless dump shape — all pass verbatim against the current
   engines. Tickets 83/84/87 did not break any seam the studio uses.
   No xfail needed; no seam needs its own ticket.

Deviations from the proposal:

- The session fixture uses `tmp_path_factory` (pytest's session-scoped
  tmp); `tmp_path` itself is function-scoped and cannot back a session
  fixture.
- The world fixture uses the tracked pair rather than "generated once per
  session by the real tools": no FMG run needed just to build inputs
  (the FMG generation path stays covered by `test_fmg_headless_seam`),
  keeping the tier faster and deterministic.

Post-run check (the "writes nothing under a real campaign-data/"
criterion): after `run-tests.py --all`, the worktree's `campaign-data/`
contains no FILES at all — no engine-home, no scratch, no maps, no
chronicle (`find campaign-data -type f` is empty). It contains two empty
directories (`campaign-data/campaigns/`) created by
`studio/tests/conftest.py`'s `import server`: the app's dynamic-root
static mount mkdirs `campaigns_root()` at import time (server.py
`DynamicStaticFiles.__init__`). That is pre-existing behavior of ANY
studio pytest run (the fast tier does it too, on the maintainer's machine
and in CI), unchanged by this ticket, and writes no data; noted here for
honesty, no ride-along fix.

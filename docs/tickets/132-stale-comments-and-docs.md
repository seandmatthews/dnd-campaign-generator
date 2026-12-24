# 132 — Stale comments and docs in the release builder, run-tests.py and two AGENTS.md files

**Status:** proposed
**Priority:** P3 — hygiene: comments and docs that no longer match the code
**Area:** `release/build_release.py`, `run-tests.py`, `agentic-simulator/AGENTS.md`, `dnd-mapping/AGENTS.md`
**Found by:** the 2026-12-21 code review; re-verified against main `def5101` on 2026-12-23

## Problem

`release/build_release.py`:

- `:35` (module docstring) — `CampaignStudio-app-<stamp>.7z` is named as the app payload. It has
  been a ZIP since `0a4174b` (2026-10-26): `app_pack_name()` (`:877-882`) returns
  `f"CampaignStudio-app-{bundle_version()}.zip"` ("`.zip`, not `.7z` (ticket 52)"), and
  `release.yml:93` globs `CampaignStudio-app-*.zip`.
- `:103-105` — "The LZMA SDK package carries no pin: it is a fallback chain of three versions
  (first one that answers)". It is pinned (`:125-134`, `LZMA_SDK_PINS`, "Pinned by SHA256 (ticket
  75)") and there is one version (`:129`), downloaded with its sha (`:330-334`).
- `:294-295` (`download()` docstring) — "Without a pin (the LZMA SDK fallback chain) the old
  trust-the-cache behavior stands." No caller passes `sha256=None`; the unpinned branch survives
  only as the behaviour `test_download_without_a_pin_keeps_the_old_trust` pins.
- `:1050-1051` (`verify_sfx()`) — "a "normal" (&-free, but the repo path itself contains &)
  spelling". The path has carried no `&` since the 2026-10-04 rename, as `:179-180` and
  `:641-642` say.
- `:30-32` — the Usage block lists six flags; `--release TAG` (`:1314-1318`) is missing.

`run-tests.py`:

- `:4-5` — "fast tier: agentic-simulator, verification, studio unit tests (seconds; engines
  mocked)". `BASE_FAST_SUITES` (`:33-37`) also runs four dnd-mapping suites, `build_suite_plan()`
  adds the JS suites and the Playwright `studio-e2e` leg (`:84-91`), and `docs/WORKFLOW.md:40-41`
  times the tier at 9–10 minutes.

`agentic-simulator/AGENTS.md`:

- `:70-71` — "(`LLM_MAX_CALLS`, default 24)". Since `081a923` (2026-12-03) the default is
  roster-scaled: `src/tick.py:250-251` calls
  `llm.begin_run(limit=llm.env_limit() or max(24, 3 * len(working["factions"]) + 6))`.

`dnd-mapping/AGENTS.md`:

- `:54-56` — "FMG's adds `--ignore-scripts` because npm runs scripts through cmd.exe, which cannot
  handle the `&` in this repo's default path". The `&` is history: `setup-tools.py:179-180` ("the
  `&` this repo's path carried until the 2026-10-04 rename (the flag stays)") and
  `dnd-mapping/vendor-patches/fmg/README.md:41-42` already say so.

## Proposal

Rewrite each statement in place. No behaviour changes, and no comment beyond the ones above.

1. `build_release.py` docstring: name the app payload `.zip`; add `[--release TAG]` to the Usage
   block; say the LZMA SDK is pinned like the other downloads, with one version
   (`LZMA_SDK_VERSIONS` stays a list because the tests index it). `download()`: drop the SDK
   example. `verify_sfx()`: "&-free spelling", without the claim about the repo path.
2. `run-tests.py` docstring: list the suites as run — agentic-simulator, verification, the four
   dnd-mapping suites, studio, the JS suites, and the e2e leg when its node_modules exists; drop
   "(seconds".
3. `agentic-simulator/AGENTS.md`: "`LLM_MAX_CALLS`, else a roster-scaled ceiling,
   `max(24, 3 × factions + 6)`".
4. `dnd-mapping/AGENTS.md`: keep the rule, state the reason as history — the repo path carried `&`
   until the 2026-10-04 rename, and a user's path still can.

## Acceptance criteria

- [ ] The builder's docstring lists every `main()` flag, names the app payload `.zip`, and its
      source no longer calls the LZMA SDK unpinned or the repo path `&`-bearing — pinned by
      `studio/tests/test_build_release.py::test_builder_docs_agree_with_the_code` (new; flags
      scanned from `inspect.getsource(build_release.main)`)
- [ ] run-tests.py's docstring names every suite family and no longer says "(seconds" — pinned by
      `studio/tests/test_system.py::test_run_tests_docstring_names_every_suite_family` (new; that
      module already loads run-tests.py in `test_version_lock_and_test_discovery`)
- [ ] Ground rule 3 states the roster-scaled ceiling — pinned by
      `studio/tests/test_run_timeouts.py::test_agents_md_states_the_roster_scaled_ceiling` (new;
      beside `test_week_timeout_derives_from_the_engine_post_ceiling`, which pins the value as
      `max(24, 3 * 5 + 6)`)
- [ ] Every statement of the `--ignore-scripts` reason describes the `&` as history — pinned by
      `studio/tests/test_setup_tools.py::test_ignore_scripts_reason_is_stated_as_history` (new;
      reads `dnd-mapping/AGENTS.md`, `setup-tools.py` and the vendor-patches README)

# 82 — Harden maps/table CLI args, links, assemble, spine, obsidian_vault, and doctor

**Status:** completed (2026-12-02)
**Priority:** P2 — CLI option injection in `table.py`/`maps.py`; `post_site` TOCTOU overwrite; `links.linkify_markdown` corrupts frontmatter/statblocks; `doctor.migrate_data_root` overwrites `cand_new` and `cmd /c` injection
**Area:** `studio/routers/table.py`, `studio/routers/maps.py`, `studio/links.py`, `studio/assemble.py`, `studio/spine.py`, `studio/doctor.py`, `studio/obsidian_vault.py`, `studio/session_notes.py`, `studio/run.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **CLI option injection & `maps.py` job bugs (`studio/routers/table.py:138-140`, `studio/routers/maps.py:562-569, 786, 874-899, 930-1042`):**
   - `post_publish_presets` (`["--pack", pack]`), `post_site` (`--seed`, `--name` — zero validation on `seed`, allowing flag injection and raw Markdown/wiki-link injection into companion notes at line 1039), and `post_city` (`--burg`) pass unvalidated strings as separate CLI arguments.
   - `post_site` checks `_refuse_map_collision()` only at submit time (not inside `job(log)`), allowing two queued jobs to silently overwrite each other; never cleans shared `engine_dir` before running (picking up stale `*.uvtt`); and never calls `_stub_place_page` when `body.place` is supplied.
   - `post_world_map` resolves `source` at submit time (stale if a queued `post_world` runs first) and never calls `canon.snapshot()`; `post_world` leaves stale `world/source.map` behind when force-regenerating `source.json`.
2. **`links.py` & `assemble.py` & `spine.py` domain bugs (`studio/links.py:232, 345-358`, `studio/assemble.py:131, 364-366, 499-500, 630-635, 685, 700`, `studio/spine.py:651-673, 862-893, 969-979, 1257-1290`):**
   - `links.linkify_markdown()` does not skip YAML frontmatter, code fences (including ```` ```statblock ````), or inline code spans, corrupting them with `[[...]]`; `links._build_index()` line 232 suppresses map-vs-chronicle collisions contrary to its comment.
   - `assemble.py` joins `meta.atlas.world_source` without containment check (line 131), crashes on comment-only `params.yaml` (`None`), sorts `"week 10" < "week 2"` lexicographically, crashes on `.relative_to(root)` when `CAMPAIGN_DATA_ROOT` is external, and deletes `lore/entities/*.md` non-atomically before regenerating.
   - `spine.load_campaign_yaml()` and `load_geography()` lack `isinstance(doc, dict)` checks (500s across `summary`/`briefing`/`maps`); `apply_statblock_fence()` does not verify a closing ` ``` ` line; `migrate_entities_yaml_to_pages()` crashes mid-loop on empty/reserved slugs leaving partial pages while `entities.yaml` remains un-deleted.
3. **`doctor.py`, `obsidian_vault.py`, `session_notes.py`, and `run.py` bugs (`studio/doctor.py:124-127, 156, 224-245, 376-379, 558-639, 716, 812-820, 858-878, 930-958`, `studio/obsidian_vault.py:52-73, 148-166`, `studio/session_notes.py:43, 270`, `studio/run.py:18, 55-62`):**
   - `doctor.migrate_data_root()` skips collision checks on `cand_new` (silently overwriting files), releases lock probes before moving (TOCTOU), leaves partial migrations on error, and prints directly instead of using `out`.
   - `doctor.check_engines()` releases `ENGINE_LOCK` before spawning `tick.py` and ignores `engine_home_lock_held()`.
   - `doctor._version_of()`/`_npm_cmd()` pass `.cmd`/`.bat` paths through `cmd /c` (metacharacter execution on `&`/`|`); `plan_fixes()` runs a no-op `npm install` on FMG vendor-patch drift; `check_node()` flags Linux/macOS `node` as non-`.exe` shims; `probe_llm()` emits Z.ai 1113 hints for non-Z.ai providers; `_node_import_ok()` hardcodes `"node"` and returns `True` when missing/timed out; `check_vault()` overwrites dangling-link count on collisions.
   - `obsidian_vault.py` opens `obsidian.json` without `utf-8-sig` (fails on BOM), wipes non-dict `"vaults"`, destroys symlinks on `os.replace`, leaks raw `OSError` (500), and treats whitespace-only `OBSIDIAN_CONFIG` as a relative filename.
   - `session_notes.py` CLI leaks raw tracebacks on `OSError`/`UnicodeDecodeError`/`CampaignError`; `run.py` crashes on non-int `STUDIO_PORT` and never cancels the 1.5s browser-open timer on early `uvicorn` failure.

## Proposal

1. `routers/table.py` & `routers/maps.py`:
   - Validate `pack`, `seed` (match `_SEED_RE`), `site_name` (reject leading `-`, cap length), and `burg` (reject leading `-`, cap length) and pass `--flag=value` form to subprocesses.
   - Re-check `_refuse_map_collision()` inside `post_site`'s `job(log)` under the campaign lock; clear/use a clean temp subdir in `engine_dir`; call `_stub_place_page` when `body.place` is provided.
   - Resolve `world` source inside `post_world_map`'s job and call `canon.snapshot()`; remove stale `world/source.map` when `post_world` writes `source.json`.
2. `links.py`, `assemble.py`, `spine.py`:
   - Skip YAML frontmatter, fenced code blocks, and inline code spans in `linkify_markdown()`; narrow map-collision suppression in `_build_index()` to map-vs-entity only.
   - Add containment check for `world_source`, numeric week sorting, `None`-safe `params.yaml`, safe path display for external `CAMPAIGN_DATA_ROOT`, and staged entity regeneration in `assemble.py`.
   - Require `isinstance(doc, dict)` in `load_campaign_yaml()`/`load_geography()`, require closing fence in `apply_statblock_fence()`, and pre-validate all slugs before writing in `migrate_entities_yaml_to_pages()`.
3. `doctor.py`, `obsidian_vault.py`, `session_notes.py`, `run.py`:
   - Fix `migrate_data_root()` to check collisions in `cand_new`, hold locks during moves, report/roll back partial errors cleanly, and write via `out`.
   - Hold `ENGINE_LOCK` (non-blocking try) and check `engine_home_lock_held()` during `check_engines()`.
   - Avoid `cmd /c` metacharacter interpretation (or validate/escape paths cleanly), copy vendor patch in `plan_fixes()` on patch drift, fix `check_node()` Windows-only check, gate Z.ai 1113 hint on `api.z.ai`, use `engines.node_executable()` in `_node_import_ok()`, and preserve dangling-link detail in `check_vault()`.
   - Read `obsidian.json` with `utf-8-sig`, refuse non-dict `"vaults"`, resolve symlink targets before atomic replace, wrap `OSError` as `ObsidianConfigError`, and strip `OBSIDIAN_CONFIG`.
   - Catch CLI errors cleanly in `session_notes.py`; validate `STUDIO_PORT` and cancel the browser timer on `uvicorn` exit in `run.py`.

## Acceptance criteria

- [x] `post_publish_presets`, `post_site`, and `post_city` reject `--flag` / invalid `seed` inputs with 422; `post_site` re-checks collisions inside the job and stubs `body.place`; `post_world_map` snapshots canon — pinned by `studio/tests/test_sites_job.py::test_site_seed_validation_and_in_lock_collision` and `test_table_setup.py::test_publish_presets_rejects_flag_injection`
- [x] `links.linkify_markdown()` never mutates YAML frontmatter, ```` ```statblock ```` fences, or inline code — pinned by `studio/tests/test_vault.py::test_linkify_skips_frontmatter_and_code_blocks`
- [x] `spine.load_campaign_yaml()`/`load_geography()` raise `CampaignFileError` on non-dict YAML; `apply_statblock_fence()` rejects unclosed fences — pinned by `studio/tests/test_statblock_fence.py::test_unclosed_fence_rejected` and `test_campaigns.py::test_non_dict_campaign_and_geography_422`
- [x] `doctor.migrate_data_root()` refuses collisions in `cand_new`, `check_engines()` respects `ENGINE_LOCK`, and `plan_fixes()` repairs vendor-patch drift — pinned by `studio/tests/test_data_root.py::test_migrate_refuses_cand_new_collision` and `test_doctor_fix.py::test_plan_fixes_repairs_vendor_patch_drift`
- [x] `obsidian_vault` handles UTF-8 BOM, refuses non-dict `"vaults"`, preserves symlink targets, and wraps `OSError` — pinned by `studio/tests/test_obsidian_vault.py::test_obsidian_bom_malformed_vaults_and_oserror`

## Implementation notes (2026-12-02)

- **`studio/routers/table.py` & `studio/routers/maps.py`:**
  - Validated `pack` (`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`) and `site` (no leading `-`, control chars, >120 chars) in `table.py`; tightened `_SEED_RE` (`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`) and validated `burg`, `site_name`, and `seed` in `maps.py`.
  - `post_site` re-checks `_recorded_map_identity` inside the job under the campaign lock, cleans stale `engine_dir` artifacts before running, and calls `_stub_place_page()` when `body.place` is supplied.
  - `post_world_map` re-resolves `spine.world_source(name)` inside the job and commits `canon.snapshot()`; `post_world` unlinks stale `world/source.*` siblings after copying `source.json`.
- **`studio/links.py`, `studio/assemble.py`, `studio/spine.py`:**
  - `links.linkify_markdown()` computes `_protected_spans()` to skip YAML frontmatter, fenced code blocks (including ```` ```statblock ````), inline code spans, headings, and table rows; narrowed map-collision suppression in `_build_index()` strictly to `{map, entity}`.
  - `assemble.py` checks `world_source` containment inside `mapping`, sorts timeline weeks numerically, stages entity writes before removing stale pages, guards comment-only `params.yaml`, and uses `_rel()` for external `CAMPAIGN_DATA_ROOT`.
  - `spine.load_campaign_yaml()`/`load_geography()` raise `CampaignFileError` on non-dict YAML; `apply_statblock_fence()` requires a closing ``` line; `migrate_entities_yaml_to_pages()` pre-validates all filenames before writing any page.
- **`studio/doctor.py`, `studio/obsidian_vault.py`, `studio/session_notes.py`, `studio/run.py`:**
  - `doctor.migrate_data_root()` uses `out()` everywhere, checks `cand_new` file collisions before any move, holds `ENGINE_LOCK` + re-checks file locks before moving, and rolls back moved items on error.
  - `doctor.check_engines()` holds `ENGINE_LOCK` across the simulator probe and checks `engine_home_lock_held()`; `plan_fixes()` copies the tracked FMG vendor patch on patch drift; `_version_of()`/`_npm_cmd()` reject cmd.exe metacharacters and use `cmd /d /c`; `check_node()` gates the `.exe` shim warning on Windows; `probe_llm()` checks `urlparse(url).hostname == "api.z.ai"`; `_node_import_ok()` uses `engines.node_executable()` and reports missing/timeout as `False`; `check_vault()` preserves dangling-link counts alongside collision details.
  - `obsidian_vault.py` reads with `utf-8-sig`, refuses non-dict `"vaults"`, resolves symlinks before atomic replace, wraps `OSError` in `ObsidianConfigError`, and strips `OBSIDIAN_CONFIG`.
  - `session_notes.py` catches `CampaignError`/`OSError`/`UnicodeDecodeError` cleanly; `run.py` validates `STUDIO_PORT` (`1..65535`) and cancels the browser-open timer in `finally`.

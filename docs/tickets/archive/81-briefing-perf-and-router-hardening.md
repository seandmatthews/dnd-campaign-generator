# 81 — Fix `briefing.build()` O(E×(P+C)) disk explosion and router/review/loregen/simulation hardening

**Status:** completed (2026-12-02)
**Priority:** P2 — `briefing.build()` parses tens of thousands of files per request; polled `GET /review` spawns unbounded `check.py` subprocesses; `post_create_state` TOCTOU; review/lore/simulation error-mapping and input bugs
**Area:** `studio/briefing.py`, `studio/prep.py`, `studio/forecasts.py`, `studio/loregen.py`, `studio/simdesign.py`, `studio/timeline.py`, `studio/routers/review.py`, `studio/routers/lore.py`, `studio/routers/simulation.py`, `studio/routers/quests.py`, `studio/routers/system.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **$O(E \times (P + C))$ disk-parse explosion in `briefing.build()` (`studio/briefing.py:35-52, 75-89, 138`):**
   - For every event in `state["events"]`, `build()` calls `_page_ref()` (which calls `spine.entity_pages()`, reading and YAML-parsing every entity page on disk) and `_chronicle_ref()` (which calls `spine.chronicles()`, reading every chronicle). With 200 events, 100 pages, and 50 chronicles, a single `GET /briefing` or `POST /prep` reads 30,000 files.
   - `build()` also crashes 500 on non-dict event/rumor items, treats `bool` as `int` week, and crashes on `-(i.get("week") or 0)` when a pending proposal has a string `proposed_week`.
2. **Threadpool starvation on polled `GET /review` and sync LLM routes (`studio/routers/review.py:155-167, 230-264`, `studio/routers/lore.py:318-334`):**
   - `GET /review` spawns `check.py` subprocesses (`20s` timeout per file) with no concurrency lock or mtime/hash cache; UI polling can saturate FastAPI's threadpool.
   - `post_name` (`routers/lore.py:318`) runs a synchronous 300s LLM call on the worker threadpool with unbounded `hint`.
3. **Review approval fragility (`studio/routers/review.py:119-137, 247-249, 381, 394, 438, 521-679, 717-747`, `studio/timeline.py:49-50`):**
   - Scalar `aliases: "House Ferrand"` or `new_names: "Bob"` iterates character-by-character (`'H'`, `'o'`, ... / `B.md`, `o.md`, `b.md`).
   - Case-sensitive write dedup (`line 630`) causes false 409s when a batch has both page `"Ashen Order"` and stub `"ashen order"`.
   - Overbroad `except Exception` wraps pre-publication logic, emitting misleading 500s claiming a staged transaction awaits recovery when nothing was staged; `_idempotency_key` hashes raw uncanonicalized campaign name; non-UTF-8 pending/timeline YAML raises 500 `UnicodeDecodeError`; duplicate IDs in a pending file overwrite silently.
4. **Lore, loregen, simdesign, prep, and forecasts bugs (`studio/routers/lore.py:170, 196-201, 295`, `studio/loregen.py:154-205, 407, 683-693`, `studio/simdesign.py:58-118`, `studio/prep.py:187`, `studio/forecasts.py:96-120`):**
   - `post_missing_pages` silently ignores `limit <= 0` and `targets: []` (spending LLM credits on up to 6 pages instead of 422) and skips synchronous `FedOrRefused` preflight; `post_lore_obsidian` doesn't catch `OSError` (500); `post_entries`/`post_name` have no length cap on `focus`/`hint`, and `put_style`/`post_style` have no cap on `body.text`.
   - `loregen._canon_findings` (`line 407`) uses greedy `r"\[.*\]|\{.*\}"` (broken by brackets in surrounding prose); `simdesign._ETHOS` lacks untrusted-data framing.
   - `prep._unrevealed` does not catch `CampaignFileError` from `briefing.load_disclosure()`; `forecasts.find_active` scans `*.staging` temp dirs; `forecasts.load` misses `UnicodeDecodeError`/`ValueError`.
5. **Simulation, quests, and system router bugs (`studio/routers/simulation.py:165-188, 228, 340-348, 445, 778, 809-897, 1184-1248`, `studio/routers/quests.py:81`, `studio/quests.py:407`, `studio/routers/system.py:97-118, 207`):**
   - `post_create_state` checks `state_file.is_file() and not body.force` *outside* `campaign_lock_nowait` and skips `ensure_publishable_409(name)`.
   - `GET /simulation/projects/{id}` skips `state.yaml` check (502 vs 404); `_projects_report`/`prepare_projects` let `RuntimeError` escape as 500; `prepare_projects` reads `base_week` from `candidate_doc` instead of `base_doc`; `post_why` crashes 500 on non-dict JSON; `get_view`/`post_why`/`get_simulation` crash on non-dict faction entries; `discard_forecast` / `proposal_flows.discard` return 409 instead of 404/422 on missing/invalid IDs; `SessionBody.week` allows negative integers; non-strict Pydantic `int` fields coerce JSON booleans.
   - `quests.set_status` short-circuits `noop` before checking `expected_page_revision`, and `routers/quests.py` doesn't map `PublicationError` to `publication_500`.
   - `search_campaign` reads whole files with no size cap; `/api/jobs/{id}` and `/cancel` are not campaign-scoped (optional check/query param or documented boundary).

## Proposal

1. `briefing.py` & `prep.py` & `forecasts.py`: load `entity_pages` and `chronicles` **once** per `build()` call into dict indexes; skip non-dict events/rumors and guard bool/non-int weeks; catch `CampaignFileError` on `load_disclosure()` in `prep._unrevealed()`; skip `*.staging` dirs in `forecasts.find_active()` and catch `UnicodeDecodeError`/`ValueError` in `forecasts.load()`.
2. `routers/review.py` & `timeline.py`: cache `check.py` results keyed by `(path, sha256)` under a lock; require `isinstance(..., list)` for `aliases`/`new_names` (wrapping scalar strings as `[val]` or refusing); deduplicate write targets case-insensitively; narrow `except Exception` to wrap only `publication.publish()` onward; canonicalize campaign name in `_idempotency_key`; catch `UnicodeDecodeError` → `CampaignFileError` (422); flag/avoid silent overwrite on duplicate pending IDs.
3. `routers/lore.py`, `loregen.py`, `simdesign.py`: reject `limit <= 0` and `targets == []` with 422 in `post_missing_pages` and run `FedOrRefused` preflight; cap `focus`/`hint`/`style.text` lengths; catch `OSError` in `post_lore_obsidian` → 409; extract JSON via balanced bracket scanner / `raw_decode` in `loregen._canon_findings`; add untrusted-data framing to `simdesign._ETHOS`.
4. `routers/simulation.py`, `routers/quests.py`, `quests.py`, `routers/system.py`: re-check `state_file.is_file()` and call `ensure_publishable_409()` inside `campaign_lock_nowait` in `post_create_state`; fix status codes (`404`/`422`/`502`/`503`) and dict/type guards in `simulation.py`; read `base_week` from `base_doc`; enforce `StrictInt` (or reject `bool`) and `ge=0` on week fields; verify `expected_page_revision` before `noop` in `quests.set_status` and map `PublicationError` in `routers/quests.py`; cap per-file read size in `search_campaign`.

## Acceptance criteria

- [x] `briefing.build()` calls `spine.entity_pages` and `spine.chronicles` at most once regardless of event count and handles malformed events/weeks — pinned by `studio/tests/test_briefing.py::test_briefing_caches_page_and_chronicle_loads`
- [x] `GET /review` caches `check.py` results by content hash; `review/approve` handles scalar `aliases`/`new_names`, case-colliding page+stub batches, non-UTF-8 files, and pre-publish errors without false recovery 500s — pinned by `studio/tests/test_review.py::test_review_approve_robustness_and_check_cache`
- [x] `post_missing_pages` returns 422 on `limit <= 0` or `targets: []`; `loregen._canon_findings` parses JSON surrounded by `[bracketed]` prose — pinned by `studio/tests/test_loregen.py::test_missing_pages_validation_and_json_extract`
- [x] `post_create_state` checks existence and `ensure_publishable_409` inside the campaign lock; `projects`/`why`/`discard` return accurate 404/422/502/503 status codes — pinned by `studio/tests/test_simulation.py::test_create_state_lock_and_simulation_error_mapping`
- [x] `forecasts.find_active()` ignores `*.staging` directories; `quests.set_status()` checks `expected_page_revision` before `noop` — pinned by `studio/tests/test_forecast.py::test_find_active_ignores_staging` and `test_quests.py::test_set_status_checks_revision_before_noop`

## Implementation notes (2026-12-02)

- **`studio/briefing.py`, `studio/prep.py`, `studio/forecasts.py`:**
  - `briefing.build()` loads entity pages and chronicles once via `links.build_index(name)` (sharing the vault cache with `quests.briefing_section()` and falling back to single-pass direct loads on corrupt pages), skips non-dict events/rumors and boolean weeks, and sorts non-int pending proposal weeks safely.
  - `prep._unrevealed()` catches `CampaignFileError` from `briefing.load_disclosure()` and surfaces a `disclosure/unreadable` finding.
  - `forecasts.find_active()` skips `*.staging` directories; `forecasts.load()` catches `UnicodeDecodeError`/`ValueError` and guards non-int weeks; added `ForecastNotFound` (404) and `ForecastInvalidId` (422).
- **`studio/routers/review.py`, `studio/timeline.py`:**
  - Added bounded lock-protected `(resolved_path, sha256)` cache (`_CHECK_CACHE`, `_CHECK_CACHE_LOCK`, `_CHECK_RUN_LOCK`) around `engines.run_check` in `_structural_findings()`.
  - Caught `UnicodeDecodeError` in `_load_pending()`, `get_review()`, and `timeline.load()`.
  - Added `_as_str_list()` so scalar `aliases`/`new_names` never split character-by-character; deduplicated stub targets case-insensitively against planned page drafts (`rel.casefold() in claimed`); detected duplicate IDs in `_select()` (422); canonicalized campaign name via `spine.canonical_name()` in `_idempotency_key()`; narrowed `except Exception` in `approve_items()` and `post_delete()` to wrap only `publication.publish()`.
- **`studio/routers/lore.py`, `studio/loregen.py`, `studio/simdesign.py`:**
  - `post_missing_pages` rejects `limit <= 0` and empty `targets: []` with 422 and runs a synchronous `FedOrRefused` preflight before queuing a job; capped `body.text` (`STYLE_TEXT_MAX`), `focus` (`FOCUS_MAX`), `hint` (`HINT_MAX`), and `count` (`1..NAME_COUNT_MAX`); caught `OSError` in `post_lore_obsidian` -> 409.
  - Replaced greedy regex in `loregen._canon_findings()` with `_extract_json_value()` using `JSONDecoder.raw_decode` (filtering for finding objects / lists of objects so prose `[1]` citations are skipped); added untrusted-data framing to `simdesign._ETHOS`.
- **`studio/routers/simulation.py`, `studio/proposals.py`, `studio/proposal_flows.py`, `studio/quests.py`, `studio/routers/quests.py`, `studio/routers/system.py`:**
  - `post_create_state` re-checks `state_file.is_file()` and calls `ensure_publishable_409(name)` inside `campaign_lock_nowait`.
  - Added `state.yaml` check (404) on `get_project`, mapped engine startup `RuntimeError` to 503 in `_projects_report`/`prepare_projects` and missing candidate state to 502, read `base_week` from `base_doc`, guarded non-dict factions and non-list/dict `why.py` JSON, added `StrictInt` + `ge=0` gates on week/population fields, and added `ProposalNotFound`/`ProposalInvalidId` so proposal and forecast discards return 404/422/409 accurately.
  - `quests.set_status()` checks `expected_page_revision` before returning `noop`; `routers/quests.py` maps `PublicationError` to `publication_500`; `search_campaign()` caps per-file reads at `SEARCH_FILE_MAX_BYTES` (2 MiB).

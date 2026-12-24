# 129 — studio backend smalls: five P3 fixes from the December review

**Status:** proposed
**Priority:** P3 — polish and hygiene; five unrelated small fixes, one lane
**Area:** `studio/routers/` (simulation, lore, table), `studio/spine.py`, `studio/publication.py`, `studio/places.py`, `studio/engines.py`, and their tests
**Found by:** the 2026-12-21 code review, re-verified against main `def5101` on 2026-12-23

## Problem

All five verified at main `def5101` on 2026-12-23.

1. **Engine-lock holder and summary name use the requested spelling.**
   `post_week` and `post_forecast` probe the engine lock with the raw route
   name — `if engines.ENGINE_LOCK.holder != name:`
   (`studio/routers/simulation.py:511-512, 1130-1131`) — while the holder
   was recorded under the first request's spelling (:542, :1160). With the
   lock held as `'fc5'`, `post_week('FC5')` and `post_week('fc5.')` both
   answered `409 the engine home is busy` for their own campaign's week.
   Same family: `spine.summary` answers `"name": meta.get("name") or name"`
   (`studio/spine.py:1322`) although `list_campaigns` rules "the DIRECTORY
   name is the app's address, always" (:624-632): a hand-edited
   `campaign.yaml` made the list say `fc5` and the summary `Ember-Coast`.
   The UI uses directory names; only alias-spelled URLs and API clients
   are affected.
2. **`auto_accept` is a lax `bool` on three bodies** — `GoalReviewBody`
   (`simulation.py:944`), `MissingPagesBody` and `EntriesBody`
   (`studio/routers/lore.py:120, 126`) — while `WeekBody.auto_accept` is
   `StrictBool` (`simulation.py:100`). Reproduced on pydantic 2.13.5: the
   three accept `"true"`, `"yes"` and `1` as True; `WeekBody` answers 422.
3. **Read-only `receipt()` and `transaction_snapshot()` create
   `.studio-transactions/` and its `.gitignore`**, both via `_tx_root`
   (`studio/publication.py:234-242`: `mkdir` + `write_text`; `_receipt_path`
   :835, `_tx_path` :253). Reproduced: `receipt()` on a campaign that never
   published left the directory behind; the control `transactions()` did not.
4. **A rename plus an explicit alias list resurrects a removed alias.** The
   fold merges EVERY alias on the page (`studio/places.py:1234-1240`), not
   just the old name its comment names (:1229-1230). Reproduced:
   aliases-only `patch(aliases=['Millhouse'])` → `['Millhouse']`; the same
   list with a rename → `['Millhouse', 'Old Mill', 'The Old Mill']`.
5. **Companion subprocesses are not registered for shutdown.**
   `_spawn_publisher` calls `subprocess.run` directly
   (`studio/routers/table.py:82-85`); the router never imports `engines`,
   and `_ACTIVE_PROCS` — what `terminate_active_subprocesses`
   (`studio/engines.py:383-393`) kills — is filled only in `engines._run`
   (:419-420). A publisher alive at server exit outlives it. (By reading.)

## Proposal

1. Canonicalize once at the boundary: `name = spine.canonical_name(name)`
   right after `require_campaign(name)` in `post_week` and `post_forecast`
   (ticket 56), so probe and `holder=` compare one spelling. `spine.summary`
   answers `"name": d.name` and `"title": meta.get("title") or d.name`
   (`d` is `require_campaign(name)`, `spine.py:1302`).
2. `StrictBool` on the three fields (import it in `lore.py`;
   `simulation.py` already does). The `bool(...)` wrappers can stay.
3. Split `_tx_root`: readers use a pure join. `_receipt_path` builds
   `campaign_dir / TX_DIR_NAME / "receipts" / key.json` without creating
   anything; `transaction_snapshot` validates `tx_id` through the validator
   factored out of `_tx_path`, then joins the path. Writers keep `_tx_root`.
4. In `patch`, an explicit `aliases` list REPLACES the page's aliases and
   the old name is appended to it; only a rename WITHOUT an explicit list
   merges the page's aliases (today's behaviour).
5. Factor registration out of `_run` into `engines.register_proc(proc)` /
   `engines.release_proc(proc)`, and move the spawn into
   `table._run_publisher(cmd, cwd) -> (returncode, stdout, stderr)`: `Popen`,
   register, `communicate(timeout=PUBLISH_TIMEOUT_S)`, on `TimeoutExpired`
   `engines._kill_proc_tree(proc)` and the existing 504, always release;
   stdout and stderr stay separate. Tests patching `table.subprocess.run`
   (`test_table_setup.py:102, 154, 210`; `test_lock_flag_hygiene.py:499`)
   patch `_run_publisher` instead. Out of scope: anything in `static/js`.

## Acceptance criteria

- [ ] 1 — a same-campaign alias spelling queues behind its own week instead
      of a 409, and the summary's `name` is the directory name — pinned by
      `studio/tests/test_submission_gates.py::test_same_campaign_alias_holder_queues_not_409`
      and `studio/tests/test_campaigns.py::test_summary_name_is_the_directory_name`
- [ ] 2 — `"true"`, `"yes"` and `1` are a 422 on goal-review, missing-pages
      and entries; `true` still passes validation — pinned by
      `studio/tests/test_submission_gates.py::test_auto_accept_fields_are_strict_bool`
- [ ] 3 — `receipt()` and `transaction_snapshot()` on a campaign that never
      published leave no `.studio-transactions/` behind — pinned by
      `studio/tests/test_publication.py::test_receipt_read_creates_no_transaction_directory`
- [ ] 4 — a rename with an explicit alias list yields exactly that list plus
      the old name — pinned by
      `studio/tests/test_places.py::test_rename_with_an_explicit_alias_list_does_not_resurrect_a_removed_alias`
- [ ] 5 — a running publisher is in `engines._ACTIVE_PROCS`, is gone once
      it finishes, and is killed by `terminate_active_subprocesses()` — pinned by
      `studio/tests/test_table_setup.py::test_publish_subprocess_is_registered_for_shutdown`

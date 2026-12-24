# 97 — Move synchronous LLM routes off the default worker threadpool

**Status:** completed (2026-12-23)
**Priority:** P2 — concurrent synchronous LLM requests (`POST .../lore/name`, `POST .../world-options`) pinned FastAPI's default anyio worker threadpool and stalled quick routes (health, job polls, page loads)
**Area:** `studio/routers/common.py`, `studio/routers/lore.py`, `studio/routers/maps.py`, `studio/API.md`, `studio/tests/test_llm_offload.py`
**Found by:** concurrency & route-responsiveness review, 2026-12-20

## Problem

`POST /api/campaign/{name}/lore/name` and `POST /api/campaign/{name}/world-options` were synchronous `def` routes running minutes-long `llm_client.complete()` calls on FastAPI's default anyio worker threadpool. A slow provider could tie up worker threads and freeze quick routes behind them.

## Proposal

1. Add a dedicated bounded `ThreadPoolExecutor` (`LLM_EXEC_WORKERS = 2`) guarded by a non-blocking `BoundedSemaphore` (`_LLM_SLOTS`) in `studio/routers/common.py` (`run_llm_off_pool`, `LLMBusy`, `LLM_POOL_BUSY_DETAIL`).
2. Convert both routes to `async def` and run their whole LLM pass (including `llm_client.begin_run()`) inside `run_llm_off_pool(...)`, mapping `LLMBusy` to `503`.
3. Release `_LLM_SLOTS` inside the worker thread's `finally:` (never the awaiting coroutine's `finally:`) so client disconnect / task cancellation never frees a slot while the worker thread is still blocked in `llm_client.complete()`.
4. Document the `503` pool-busy response in `studio/API.md` and pin concurrency, saturation, and cancellation in `studio/tests/test_llm_offload.py`.

## Acceptance criteria

- [x] With the default anyio pool restricted to 1 token, an in-flight `/lore/name` completion does not stall `GET /api/health` — pinned by `studio/tests/test_llm_offload.py::test_slow_name_request_does_not_stall_a_quick_route`
- [x] Saturating `LLM_EXEC_WORKERS` refuses further `/lore/name` and `/world-options` calls immediately with `503` and `LLM_POOL_BUSY_DETAIL` — pinned by `studio/tests/test_llm_offload.py::test_saturated_llm_pool_refuses_with_the_documented_503`
- [x] Cancelling an in-flight request keeps its slot held until the worker actually finishes — pinned by `studio/tests/test_llm_offload.py::test_cancelled_request_keeps_slot_held_until_worker_finishes`
- [x] `studio/API.md` documents the `503` pool-busy responses on both routes

## Implementation notes (2026-12-23)

Finished from the 2026-12-21 WIP lane (`74a75dd`): fixed a concurrency bug found during review where `_LLM_SLOTS.release()` ran in the coroutine's `finally:` rather than the worker thread's `finally:` (which would release a slot prematurely on client disconnect), added `test_cancelled_request_keeps_slot_held_until_worker_finishes`, and verified `test_llm_offload.py`, `test_api_doc.py`, `test_lore.py`, `test_maps.py`, and `ruff`.

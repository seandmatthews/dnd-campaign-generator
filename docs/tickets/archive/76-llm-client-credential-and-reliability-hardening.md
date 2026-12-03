# 76 — LLM client credential isolation, redirect safety, and stream/budget hardening

**Status:** completed (2026-12-02; 65 studio + 25 simulator + check.py tests passed)
**Priority:** P1 — Z.ai API key exfiltrated to custom `LLM_BASE_URL` and across HTTP redirects; `post_world_options` permanently exhausts thread-local budget; stream errors & empty `providerRules` crash
**Area:** `studio/llm_client.py`, `agentic-simulator/src/llm.py`, `verification/check.py`, `studio/doctor.py`, `studio/routers/maps.py`, `studio/engines.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Z.ai API key exfiltrated to custom `LLM_BASE_URL` (`studio/llm_client.py:98-119`, `agentic-simulator/src/llm.py:106-127`, `verification/check.py:312-332`):**
   - When a user sets `LLM_BASE_URL=https://custom.example/v1` (or local Ollama/LM Studio) and leaves `LLM_API_KEY` unset/empty, `resolve_config()` unconditionally falls back to `_find_legacy_key()` / `_find_key()`, harvesting `$ZAI_API_KEY` or `~/.zcode/v2/provider_config.json` and sending the private Z.ai API key in `Authorization: Bearer` to the third-party host.
2. **HTTP redirect credential leakage & arbitrary URL schemes (`studio/llm_client.py:142-168`, `agentic-simulator/src/llm.py:147-151`, `studio/doctor.py:693-698`, `verification/check.py:390-405`):**
   - All callers pass `Authorization: Bearer <key>` to `urllib.request.urlopen()` with default redirect handling and no scheme allowlist. Python's `urllib` accepts `file://`/`ftp://` and forwards `Authorization` across 301/302/307/308 redirects to arbitrary hosts.
   - `engines.py:568` and `doctor.py:701, 726` persist/display `cfg["url"]` verbatim without stripping embedded `user:pass@` or query-string tokens.
3. **Uncaught transient stream/parse errors, malformed choices, and `providerRules: []` crash (`studio/llm_client.py:85-95, 146-168, 276-286`, `agentic-simulator/src/llm.py:97-102, 272-273`, `verification/check.py:307, 400, 461`):**
   - `_post_json()` only catches `HTTPError` and `URLError`. Mid-stream `TimeoutError`/`socket.timeout`, `http.client.RemoteDisconnected`, `http.client.IncompleteRead`, `ConnectionResetError`, `ssl.SSLError`, and `json.JSONDecodeError` (200 HTML proxy page) are never retried and escape as raw exceptions (500s instead of 503).
   - `choice["message"].get("content")` crashes on non-dict `choice` or `message: null`; `resp.read()` has no size cap; `max_tokens <= 0` loops until `BudgetExceeded`.
   - When `~/.zcode/v2/provider_config.json` has `"providerRules": []`, `order = list(range(1, 0)) + [0]` raises an unhandled `IndexError` outside `try/except` in all three files.
4. **Thread-local budget exhaustion & sticky limits (`studio/routers/maps.py:302-329`, `studio/llm_client.py:200-216`, `agentic-simulator/src/llm.py:34-42, 204`):**
   - `routers/maps.py:post_world_options()` never calls `llm_client.begin_run()`. On FastAPI's reused worker threads, `b["calls"]` accumulates monotonically until hitting `LLM_MAX_CALLS` (24), permanently failing `post_world_options` on that thread with `503 BudgetExceeded`.
   - `llm_client.begin_run(limit=None)` preserves any previous custom `b["limit"]` set by an earlier run on that thread instead of resetting to `env_limit() or 24`.
   - `agentic-simulator/src/llm.py` freezes `_BUDGET["limit"]` at import time and still checks a legacy `agentic-simulator/llm.env` fallback that `studio/llm_client.py` ignores, letting engine and studio talk to different providers.

## Proposal

1. Restrict `_find_legacy_key()` / `_find_key()` fallback to ONLY when `not base or base == API_BASE_DEFAULT` across all three clients (`studio/llm_client.py`, `agentic-simulator/src/llm.py`, `verification/check.py`). Guard `if not isinstance(rules, list) or not rules: return ""` inside `try/except`.
2. Validate `cfg["url"]` starts with `http://` or `https://`; build a custom `urllib.request.OpenerDirector` whose `HTTPRedirectHandler` strips `Authorization` when the redirect target changes scheme/host/port (or disables redirects for POSTs), and apply it in all three clients and `doctor.probe_llm()`.
3. Strip userinfo (`user:pass@`) and query strings from `base_url` before recording in `run_record` or `/api/doctor` output.
4. In `_post_json()` across all three clients: catch and retry `(TimeoutError, OSError, http.client.HTTPException)` on `urlopen`/`resp.read()`, cap `resp.read()` (e.g., 16 MB), catch `json.JSONDecodeError` as a readable `RuntimeError`, validate `isinstance(choices, list)` and `isinstance(choice.get("message"), dict)`, and validate `max_tokens > 0`.
5. Fix `llm_client.begin_run(limit=None)` to always reset `b["limit"] = max(1, int(limit)) if limit is not None else (env_limit() or 24)`; call `llm_client.begin_run()` at the start of `routers/maps.py:post_world_options()`; align `agentic-simulator/src/llm.py` budget/env resolution with `studio/llm_client.py` (drop or warn on legacy `agentic-simulator/llm.env` drift and refresh limit in `begin_run()`).

## Acceptance criteria

- [x] Setting custom `LLM_BASE_URL` with empty `LLM_API_KEY` never returns `$ZAI_API_KEY` or `~/.zcode` keys in any of the 3 clients — pinned by `studio/tests/test_llm_config.py::test_custom_base_never_leaks_legacy_zai_key` and `agentic-simulator/tests/test_llm.py::test_custom_base_never_leaks_legacy_zai_key`
- [x] Non-`http(s)` URLs are refused and cross-host redirects strip `Authorization` — pinned by `studio/tests/test_llm_config.py::test_scheme_and_redirect_strip_auth`
- [x] Mid-stream `TimeoutError`/`IncompleteRead`, HTML-200 `JSONDecodeError`, `message: null`, and empty `providerRules: []` all produce readable `RuntimeError` (never raw `IndexError`/`KeyError`/`JSONDecodeError`) — pinned by `studio/tests/test_llm_config.py::test_stream_and_malformed_response_resilience`
- [x] `post_world_options()` resets thread-local budget per request and `begin_run(limit=None)` resets sticky custom limits — pinned by `studio/tests/test_maps.py::test_world_options_resets_llm_budget` and `test_llm_config.py::test_begin_run_resets_custom_limit`
- [x] `base_url` with `user:pass@` or `?token=` is sanitized in `run_record` and `/api/doctor` — pinned by `studio/tests/test_doctor.py::test_doctor_redacts_url_credentials`

## Implementation notes (2026-12-02)

- Restricted `_find_legacy_key()` / `_find_key()` fallback to the default Z.ai endpoint only across `studio/llm_client.py`, `agentic-simulator/src/llm.py`, and `verification/check.py`, and guarded empty/malformed `providerRules` inside `try/except`.
- Added `_check_http_url()` (`http://`/`https://` allowlist) and `_SafeRedirectHandler` (stripping `Authorization` on cross-origin redirects) across all three clients and `studio/doctor.py:probe_llm()`, plus `sanitize_url()` for redacting embedded credentials/query tokens in `run_record_identity()` and `/api/doctor` output (also gating `doctor.probe_llm()`'s `1113` hint on `api.z.ai`).
- Hardened `_post_json()` and `complete()`/`_complete()` to retry mid-stream `(TimeoutError, OSError, http.client.HTTPException)`, cap response reads at 16 MiB (with zero-arg fallback for test fakes), convert non-JSON 200s and malformed `choices[0].message` to readable `RuntimeError`, and validate `max_tokens > 0`.
- Fixed `begin_run(limit=None)` to reset sticky custom limits back to `env_limit() or 24` in all three clients, and added `llm_client.begin_run()` to `studio/routers/maps.py:post_world_options()`. Updated `test_llm_config.py::test_zai_hint_only_for_zai_urls` to supply its own `LLM_API_KEY` for the custom OpenAI base URL.

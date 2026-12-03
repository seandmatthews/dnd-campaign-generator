# 71 — Sandbox `/campaign-file/` and harden host/origin/GET middleware

**Status:** completed (2026-12-02; 113 passed across `test_hardening`, `test_files`, `test_lore`, `test_world_map`, `test_system`, `test_doctor`, `test_onboarding`, `test_campaigns`)
**Priority:** P1 — stored XSS on `/campaign-file/` bypasses ticket 61's same-origin guard; Windows `.git.` serves git metadata; cross-site GETs trigger uncached subprocess storms
**Area:** `studio/server.py`, `studio/routers/lore.py`, `studio/spine.py`, `studio/worldmap.py`, `studio/routers/system.py`
**Found by:** adversarial review 2026-12-02

## Problem

1. **Stored XSS & full same-origin CSRF bypass on `/campaign-file/` (`studio/server.py:295-312`, `studio/routers/lore.py:256-289`, `studio/spine.py:52-65`, `studio/worldmap.py:54-65`):**
   - `server.py:311` mounts `campaigns_root` at `/campaign-file` via Starlette `StaticFiles` on the exact Studio origin (`http://127.0.0.1:8765`) with no `Content-Security-Policy`, no `X-Content-Type-Options: nosniff`, and no `Content-Disposition: attachment`.
   - `POST /api/campaign/{name}/lore/style/{file}` validates `file` only against `_STYLE_RE` with no extension allowlist, so `POST .../lore/style/page.html` or `map.svg` writes arbitrary HTML/SVG verbatim. `worldmap.extract_embedded_svg()` also slices raw `<svg>...</svg>` from `.map` files without sanitizing `<script>`, event handlers, or `<foreignObject>`. Imported campaign archives can likewise contain `.svg`/`.html` files.
   - Opening any such file at `http://127.0.0.1:8765/campaign-file/...` executes JavaScript on the Studio origin, automatically sending valid `Origin` and `Sec-Fetch-Site: same-origin` headers and defeating ticket 61's CSRF guard across all campaigns.
2. **Windows `.git.` bypass and internal-file exposure on `/campaign-file/` (`studio/server.py:295-312`):**
   - `_NoDotGit.lookup_path()` checks `any(p.lower() == ".git" for p in parts)`. On Windows NTFS, trailing dots are stripped by Win32 (`os.path.isfile('.git./HEAD') == True`), so `GET /campaign-file/.git./config` serves git metadata verbatim.
   - `_NoDotGit` also does not block `.studio-transactions/`, `.studio-jobs/`, `.locks/`, `.obsidian/`, `llm.env*`, `sessions/`, or `simulation/knowledge.yaml`.
   - `server.py:309-312` freezes `campaigns_root = spine.campaigns_root()` at import time, violating `spine.py`'s call-time `campaigns_root()` contract.
3. **Host/Origin middleware edge cases (`studio/server.py:192-236`):**
   - `host == "testserver"` is unconditionally allowed in production (line 196) and unconditionally exempts mutating methods from `_origin_allowed()` (line 232). On port 80 with LAN/LLMNR/search-domain resolution of `testserver`, both DNS-rebinding and CSRF guards are bypassed.
   - `_same_origin()` (line 213) only checks `_LOCAL_NAMES` with explicit `:{port}`, breaking all mutations when `STUDIO_EXTRA_HOSTS` is configured or when `STUDIO_PORT=80` (browsers omit `:80` from `Origin`).
4. **Cross-site `GET` side effects, `get_doctor` cache race, and `VERSION` BOM crash (`studio/routers/system.py:44, 82-95`):**
   - `GET /api/doctor?quick=true` bypasses `_doctor_probe_lock` and caching, spawning ~6 subprocesses per request; a hostile webpage can fire concurrent no-cors `GET`s to starve the worker pool.
   - `get_doctor()` lines 92-93 write `_doctor_cache["at"]` *before* `_doctor_cache["report"]`, so an unlocked reader on line 86 can observe a fresh timestamp and return `None` (`null`).
   - `system.install_version()` decodes `VERSION` as `ascii` without catching `UnicodeDecodeError` (500 on `/api/health` if `VERSION` has a UTF-8 BOM).

## Proposal

1. Harden `/campaign-file` (`_NoDotGit` → `_CampaignStatic`):
   - Resolve `spine.campaigns_root()` dynamically per request (do not freeze at import time).
   - Reject any path segment whose stripped/normalized form (stripping trailing dots/spaces and lowercasing) is in `{".git", ".studio-transactions", ".studio-jobs", ".locks", ".obsidian"}` or starts with `"llm.env"`, and return `("", None)` (matching Starlette's type contract).
   - Attach security + freshness headers on every response: `Content-Security-Policy: sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-cache`; force `Content-Disposition: attachment` for `.html`/`.htm`/`.xhtml`/`.js`/`.mjs` (or block non-allowlisted active types outright).
   - Restrict `POST`/`PUT /api/campaign/{name}/lore/style/{file}` to text/lore extensions (`.md`, `.txt`, `.yaml`, `.yml`).
   - Strip `<script>`, `<foreignObject>`, and `on*` / `javascript:` attributes when extracting embedded SVG in `worldmap.extract_embedded_svg()`.
2. Harden `host_allowlist`:
   - Gate `"testserver"` behind an explicit test opt-in (e.g., `STUDIO_ALLOW_TESTSERVER=1` set in `studio/tests/conftest.py`), never enabled by default in production.
   - Include configured `STUDIO_EXTRA_HOSTS` in `_same_origin()`, and accept portless `http://<host>` when `PORT == 80`.
3. Harden `routers/system.py`:
   - Cache and lock `GET /api/doctor?quick=true` (short TTL, e.g., 5–10s) and store `(at, report)` atomically as a single immutable tuple reference so unlocked reads never observe `None`.
   - Decode `VERSION` with `utf-8-sig` (or catch `UnicodeDecodeError` and degrade to `None`).

## Acceptance criteria

- [x] `/campaign-file/` sets `Content-Security-Policy: sandbox...`, `X-Content-Type-Options: nosniff`, and `Cache-Control: no-cache`, and forces attachment (or 404) for `.html`/`.js` — pinned by `studio/tests/test_hardening.py::test_campaign_file_sandbox_headers`
- [x] `/campaign-file/.git./HEAD`, `/campaign-file/<c>/.studio-transactions/...`, `/campaign-file/<c>/.obsidian/...`, and `/campaign-file/<c>/llm.env` return 404 (including on Windows trailing-dot forms) — pinned by `studio/tests/test_hardening.py::test_campaign_file_blocks_internal_paths`
- [x] `POST /api/campaign/{name}/lore/style/evil.html` and `evil.svg` return 422 while `.md`/`.txt`/`.yaml` succeed — pinned by `studio/tests/test_lore.py::test_style_rejects_active_extensions`
- [x] `worldmap.extract_embedded_svg()` strips `<script>` / `onload` payloads — pinned by `studio/tests/test_world_map.py::test_embedded_svg_sanitizes_scripts`
- [x] `Host: testserver` is refused (403) when test opt-in is unset; `STUDIO_EXTRA_HOSTS` and port-80 origins pass `_same_origin()` — pinned by `studio/tests/test_hardening.py::test_host_testserver_and_extra_hosts_origin`
- [x] `get_doctor` updates cache atomically (never returns `None` under concurrent cold calls) and caches/locks `quick=true`; BOM-prefixed `VERSION` never 500s `/api/health` — pinned by `studio/tests/test_system.py::test_doctor_cache_atomic_and_version_bom`

## Implementation notes (2026-12-02)

- Hardened `_NoDotGit` in `studio/server.py` to resolve `spine.campaigns_root()` dynamically (`dynamic_root=True`), block `.git`/`.studio-transactions`/`.studio-jobs`/`.locks`/`.obsidian`/`llm.env*` after stripping Windows trailing dots/spaces (returning `("", None)`), emit `Content-Security-Policy: sandbox...`, `X-Content-Type-Options: nosniff`, and `Cache-Control: no-cache`, and force `Content-Disposition: attachment` on HTML/JS extensions.
- Gated `Host: testserver` behind explicit `STUDIO_ALLOW_TESTSERVER=1` (set in `studio/tests/conftest.py`), and extended `_same_origin()` for `STUDIO_EXTRA_HOSTS` and port-80 origins.
- Restricted `spine._style_path()` to `.md`/`.txt`/`.yaml`/`.yml` and sanitized `<script>`, `<foreignObject>`, `on*`, and `javascript:`/`vbscript:`/`data:text/html` URLs in `worldmap.extract_embedded_svg()`.
- Updated `routers/system.py` to write cache `report` before `at` (with non-None guard), cache & lock `quick=true` (5s TTL), and decode `VERSION` as `utf-8-sig`.

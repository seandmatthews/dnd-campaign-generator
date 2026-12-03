"""LLM client for studio generation — the M2 wiring.

Copied PATTERN from agentic-simulator/src/llm.py, per D1: no imports across
projects, the seam is subprocess/HTTP only. Both clients speak the same
OpenAI-compatible /chat/completions shape and read the same llm.env.

Provider config (llm.env at the repo root — see llm.env.example):

    LLM_BASE_URL   the provider's API base (…/v1, …/v4), no /chat/completions
    LLM_API_KEY    the provider key
    LLM_MODEL      the model name (required when the base is not the default)

Precedence: process environment beats llm.env beats the built-in Z.ai
defaults. The legacy key discovery ($ZAI_API_KEY, then the ZCode CLI's
~/.zcode/v2/provider_config.json) still applies when LLM_API_KEY is unset —
the coding endpoint (…/coding/paas/v4) is the default base because the
pay-as-you-go endpoint returns 1113 even when the plan pool is fine (D6).
A custom LLM_BASE_URL turns this into a plain OpenAI-compatible client
(OpenAI, OpenRouter, Ollama, LM Studio — any /chat/completions server).

Self-extending budget: reasoning models burn the token budget on thought
(the API has no unbounded setting), so a budget that runs out mid-thought
returns an empty or mid-sentence answer with finish_reason "length". When
that happens, double the budget and retry, keeping the longest content seen.
Transient HTTP failures (429/5xx) get a short backoff-and-retry; hard HTTP
errors raise RuntimeError carrying the body snippet — plus the Z.ai
endpoint hint only when actually talking to Z.ai. Token usage is logged per
call so cost is never invisible.
"""

import http.client
import json
import logging
import os
import pathlib
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

_log = logging.getLogger("studio.llm")

STUDIO_DIR = pathlib.Path(__file__).resolve().parent
ENV_FILE = STUDIO_DIR.parent / "llm.env"

API_BASE_DEFAULT = "https://api.z.ai/api/coding/paas/v4"
MODEL_DEFAULT = "glm-5.3-flash"

_CONFIG = pathlib.Path.home() / ".zcode" / "v2" / "provider_config.json"

# Transient statuses worth a retry: rate limit and gateway churn.
_RETRYABLE = (429, 500, 502, 503, 504)
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024  # 16 MiB cap on one provider reply


def sanitize_url(url: str) -> str:
    """Strip embedded userinfo (user:pass@) and query tokens before recording
    or displaying a provider URL."""
    try:
        p = urllib.parse.urlsplit(str(url or ""))
        if not p.scheme or not p.hostname:
            return str(url or "")
        host = f"[{p.hostname}]" if ":" in p.hostname else p.hostname
        netloc = f"{host}:{p.port}" if p.port else host
        return urllib.parse.urlunsplit((p.scheme, netloc, p.path, "", ""))
    except ValueError:
        return str(url or "")


def _check_http_url(url: str) -> None:
    p = urllib.parse.urlsplit(str(url or ""))
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        raise RuntimeError(
            f"unsupported LLM_BASE_URL scheme (only http:// and https:// "
            f"are allowed): {sanitize_url(url)}")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strip Authorization on cross-origin redirects so a redirected
    endpoint can never harvest the provider API key (ticket 76)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        old_p = urllib.parse.urlsplit(req.full_url)
        new_p = urllib.parse.urlsplit(new_req.full_url)
        if (old_p.scheme.lower(), old_p.hostname, old_p.port) != (
                new_p.scheme.lower(), new_p.hostname, new_p.port):
            new_req.remove_header("Authorization")
            new_req.unredirected_hdrs.pop("Authorization", None)
        return new_req


_ORIG_URLOPEN = urllib.request.urlopen
_SAFE_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


def _urlopen(req, timeout):
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        return urllib.request.urlopen(req, timeout=timeout)
    return _SAFE_OPENER.open(req, timeout=timeout)


def read_env_file(path=None):
    """An .env-style file as a dict: KEY=VALUE lines, '#' comments, blank
    lines skipped, surrounding quotes stripped, UTF-8 with or without BOM
    (Notepad). Returns {} when the file is absent — llm.env is optional by
    design; the studio runs read-only without any key."""
    path = pathlib.Path(path or ENV_FILE)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if k:
            out[k] = v
    return out


def _find_legacy_key():
    """The pre-llm.env key discovery: $ZAI_API_KEY, else the key in
    ~/.zcode/v2/provider_config.json — rule 1 is the coding-plan key, then
    the rest scanned in order, enc: blobs skipped. '' when nothing fits."""
    if os.environ.get("ZAI_API_KEY"):
        return os.environ["ZAI_API_KEY"]
    if _CONFIG.exists():
        try:
            rules = json.loads(_CONFIG.read_text(encoding="utf-8"))[
                "config"]["providerConfigRules"]["providerRules"]
            if not isinstance(rules, list) or not rules:
                return ""
            order = list(range(1, len(rules))) + [0]
            for i in order:
                item = rules[i]
                if not isinstance(item, dict):
                    continue
                key = ((item.get("config") or {}).get("access") or {}).get("apiKey")
                if isinstance(key, str) and key and not key.startswith("enc:"):
                    return key
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return ""
    return ""


def resolve_config(env_file=None):
    """The effective LLM config: {"key", "url", "model"}. Never raises for
    a missing key (complete() turns that into its readable error); raises
    only when a custom base URL has no model — guessing a model name for a
    provider we were never told about would be slop of the config kind."""
    f = read_env_file(env_file)

    def pick(name):
        return (os.environ.get(name) or f.get(name) or "").strip()

    base = pick("LLM_BASE_URL").rstrip("/")
    model = pick("LLM_MODEL")
    is_custom_base = bool(base and base != API_BASE_DEFAULT)
    if is_custom_base and not model:
        raise RuntimeError(
            f"LLM_BASE_URL is set to {sanitize_url(base)}, but LLM_MODEL is not — set "
            "LLM_MODEL in the environment or llm.env (see llm.env.example); "
            "the model name is provider-specific")
    # Never send a legacy Z.ai key to a custom non-Z.ai LLM_BASE_URL (ticket 76).
    key = pick("LLM_API_KEY") or ("" if is_custom_base else _find_legacy_key())
    return {
        "key": key,
        "url": (base or API_BASE_DEFAULT) + "/chat/completions",
        "model": model or MODEL_DEFAULT,
    }


def _post_json(cfg, body, timeout, attempts=3):
    """One POST-and-parse with backoff on transient failures; the config is
    resolved once per call, not per attempt. Raises RuntimeError with a body
    snippet (and, for Z.ai 401/1113, the doctor's hint) — never a bare
    HTTPError. The per-run ceiling is checked and the call counted BEFORE
    every attempt, retries included: a failed POST burns provider time just
    like a successful one, and an unmetered retry loop could spend past the
    ceiling with the counter still at zero."""
    _check_http_url(cfg["url"])
    last = None
    for attempt in range(attempts):
        b = _budget()
        if b["calls"] >= b["limit"]:
            raise BudgetExceeded(
                f"per-run LLM ceiling reached ({b['limit']} calls, "
                f"~{b['tokens']} tokens metered) — run stopped "
                "incomplete; raise LLM_MAX_CALLS in llm.env or the "
                "environment, or split the work")
        b["calls"] += 1
        if attempt:
            time.sleep(min(2 ** (attempt - 1), 4))
        req = urllib.request.Request(
            cfg["url"], data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {cfg['key']}",
                     "Content-Type": "application/json"})
        try:
            with _urlopen(req, timeout=timeout) as resp:
                try:
                    raw = resp.read(_MAX_RESPONSE_BYTES + 1)
                except TypeError:
                    raw = resp.read()
            if len(raw) > _MAX_RESPONSE_BYTES:
                raise RuntimeError(
                    f"provider response exceeded {_MAX_RESPONSE_BYTES} bytes")
            try:
                return json.loads(raw)
            except ValueError as e:
                snippet = raw.decode("utf-8", "replace")[:200].strip()
                raise RuntimeError(
                    f"provider returned non-JSON body: {snippet or e}") from e
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", "replace")[:300].strip()
            except Exception:  # noqa: BLE001 — some HTTPErrors carry no body
                detail = ""
            if e.code in _RETRYABLE and attempt < attempts - 1:
                last = RuntimeError(f"HTTP {e.code}, retrying "
                                    f"(attempt {attempt + 1}): {detail}")
                continue
            hint = ""
            if "api.z.ai" in cfg["url"] and (e.code == 401 or "1113" in detail):
                hint = (" — run the studio's doctor (GET /api/doctor): the "
                        "coding endpoint needs the coding-plan key, and 1113 "
                        "means the wrong endpoint or an empty plan pool")
            raise RuntimeError(f"HTTP {e.code}: {detail}{hint}") from e
        except urllib.error.URLError as e:
            last = RuntimeError(f"network error (attempt {attempt + 1}): {e.reason}")
            if attempt == attempts - 1:
                raise last from e
        except (TimeoutError, OSError, http.client.HTTPException) as e:
            last = RuntimeError(f"stream error (attempt {attempt + 1}): {e}")
            if attempt == attempts - 1:
                raise last from e
    raise last or RuntimeError("unreachable: retry loop exhausted")


class BudgetExceeded(RuntimeError):
    """The per-run call ceiling is used up — callers stop between calls with
    a clear incomplete status instead of burning an unbounded run."""


# Per-run metering: an explicit, configurable ceiling on provider CALLS
# (token tally is an estimate — a budget guard, not an invoice). A run that
# hits it stops between calls with an incomplete status.
# Thread-local on purpose: generation jobs run one per campaign (per-campaign
# locks do not serialize each other), and a single shared meter let campaign
# B's begin_run() reset campaign A's ceiling mid-run — A's spend went
# unchecked while A's remaining calls flipped B into a spurious
# BudgetExceeded. Each thread meters its own run.
def env_limit(env_file=None):
    """LLM_MAX_CALLS as a positive int — the environment first, then
    llm.env (see llm.env.example); None when neither home sets a valid one,
    so the caller applies its own fallback — same semantics as the engine's
    llm.env_limit() (the twins drifted here once: an invalid value gave the
    engine a scaled ceiling and the studio a flat 24)."""
    raw = (os.environ.get("LLM_MAX_CALLS") or "").strip()
    if not raw:
        raw = str(read_env_file(env_file).get("LLM_MAX_CALLS") or "").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return None
_local = threading.local()


def _budget():
    b = getattr(_local, "budget", None)
    if b is None:
        b = {"calls": 0, "tokens": 0, "limit": env_limit() or 24}
        _local.budget = b
    return b


def begin_run(limit=None):
    """Reset the meter for one logical run (a week, a generation job) — on
    the calling thread. Always resets limit too so a prior custom limit
    never sticks on a reused worker thread (ticket 76)."""
    b = _budget()
    b["calls"] = 0
    b["tokens"] = 0
    b["limit"] = max(1, int(limit)) if limit is not None else (env_limit() or 24)


def run_usage():
    """Approximate metering for the run so far: {"calls", "tokens"}."""
    b = _budget()
    return {"calls": b["calls"], "tokens": b["tokens"], "limit": b["limit"]}


def complete(prompt, model=None, temperature=0.8, timeout=300, max_tokens=6144,
             max_budget=24576):
    """Ask the model; on ANY finish_reason == "length", double max_tokens up
    to max_budget (24576) and retry. A whole reply wins outright over a
    longer truncated one; a reply still cut at the budget cap comes back
    visibly marked ("[truncated]") so callers never publish a mid-thought
    cut as if it were whole. The per-run ceiling is enforced inside
    _post_json, before EVERY POST — initial calls, length-extension
    retries, and HTTP retries alike — so no attempt can spend past it (a
    failed attempt is metered too)."""
    cfg = resolve_config()
    if not cfg["key"]:
        raise RuntimeError(
            "no LLM API key found — set LLM_API_KEY in llm.env (copy "
            "llm.env.example) or in the environment; the legacy $ZAI_API_KEY "
            "and ~/.zcode/v2/provider_config.json still work too")
    if max_tokens <= 0 or max_budget <= 0:
        raise ValueError("max_tokens and max_budget must be positive")
    body = {
        "model": model or cfg["model"],
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    best = ""
    best_complete = ""
    while True:
        data = _post_json(cfg, body, timeout)
        if not isinstance(data, dict):
            # a 200 whose body is not a JSON object (a proxy returning an
            # array) takes the readable provider-error path — dereferencing
            # data.get("usage") before this guard crashed with
            # AttributeError (P3-24)
            raise RuntimeError(
                f"provider returned no choices (content filter or proxy "
                f"anomaly?); response was {type(data).__name__}, not a "
                "JSON object")
        b = _budget()
        usage = data.get("usage") or {}
        if usage:
            b["tokens"] += int(usage.get("total_tokens") or 0)
            _log.info("llm tokens (run meter ~%d calls / ~%d tokens — "
                      "estimates, not the provider's bill): prompt=%s "
                      "completion=%s", b["calls"], b["tokens"],
                      usage.get("prompt_tokens", "?"),
                      usage.get("completion_tokens", "?"))
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            shape = sorted(data)[:6]
            raise RuntimeError(
                f"provider returned no choices (content filter or proxy "
                f"anomaly?); response keys: {shape}")
        choice = choices[0]
        msg = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(msg, dict):
            raise RuntimeError(
                "provider choice carried no message object (content filter "
                "or proxy anomaly?)")
        raw_content = msg.get("content")
        content = raw_content if isinstance(raw_content, str) else ""
        if len(content.strip()) > len(best.strip()):
            best = content
        if choice.get("finish_reason") != "length":
            if content.strip():
                best_complete = content
            break
        if body["max_tokens"] >= max_budget:
            break
        body["max_tokens"] = min(max_budget, body["max_tokens"] * 2)
    if best_complete.strip():
        # a whole reply wins outright — even a shorter one: plain
        # longest-wins preferred the truncated attempt over the complete
        # answer
        return best_complete
    if best.strip():
        # the budget is spent and every attempt hit finish_reason "length":
        # the text ends mid-thought — return it visibly marked, never as if
        # it were whole
        return best + "\n\n[truncated]"
    return best

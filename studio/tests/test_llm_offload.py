"""Ticket 97: the in-request LLM passes run on a dedicated bounded pool.

The two synchronous LLM routes — POST .../lore/name and POST
.../world-options — used to run their minutes-long llm_client.complete()
on the default anyio worker threadpool (FastAPI's sync `def` lane), so a
few concurrent completions stalled every quick route behind them: job
polls, page loads, the log tail. The contract now:

- an in-flight slow completion never occupies a default worker thread —
  pinned with the pool forced to ONE token: a trivial route still
  answers within a short bound while the completion is in flight;
- saturating the dedicated pool refuses the next request on each route
  with the documented 503 and message — never a silent wait.

The fake provider blocks on threading.Events; waits are generous but
bounded, so a wedged request fails the test instead of hanging it.
"""

import asyncio
import threading
import time

import httpx

import llm_client
import server
from routers.common import LLM_EXEC_WORKERS, LLM_POOL_BUSY_DETAIL

CAMP = "testvale"
ANSWER_BOUND_S = 5.0      # how fast a quick route must answer mid-completion
ENTERED_TIMEOUT_S = 10.0  # how long the in-flight calls may take to start
RELEASE_TIMEOUT_S = 30.0  # the fake's cap; the tests always release first

NAMES_REPLY = "Ashenvale\nBriarholt\nCorvinth\n"
OPTIONS_REPLY = '{"culture_set": "world"}'


def _reply_for(prompt):
    """One fake provider answering both routes, dispatched on the prompt's
    stable markers (the same dispatch test_llm_config.py uses)."""
    if "world-map generator options" in prompt:
        return OPTIONS_REPLY
    return NAMES_REPLY


class _GatedProvider:
    """llm_client.complete stand-in: counts the calls that entered and
    blocks each on the shared release Event — the deterministic
    minutes-long provider, sped up and under test control."""

    def __init__(self):
        self.release = threading.Event()
        self._cond = threading.Condition()
        self._entered = 0

    def complete(self, prompt, *args, **kwargs):
        with self._cond:
            self._entered += 1
            self._cond.notify_all()
        if not self.release.wait(timeout=RELEASE_TIMEOUT_S):
            raise AssertionError("the test never released the provider")
        return _reply_for(prompt)

    async def wait_entered(self, n):
        deadline = time.monotonic() + ENTERED_TIMEOUT_S
        while time.monotonic() < deadline:
            with self._cond:
                if self._entered >= n:
                    return
            await asyncio.sleep(0.01)
        raise AssertionError(
            f"only {self._entered} of {n} provider calls started")


def _client():
    """An async client on the real app (TestClient is one-request-at-a-
    time; these pins need genuinely concurrent requests)."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=server.app),
        base_url="http://testserver")


def test_slow_name_request_does_not_stall_a_quick_route(
        tmp_spine_root, monkeypatch):
    """With the default worker threadpool forced to ONE token, an
    in-flight slow /lore/name completion must leave that token free:
    GET /api/health answers within the bound, and the name answer lands
    once the provider is released. (Before ticket 97 the sync route held
    the only worker for the whole completion, and health waited on the
    release — the tab-freeze the ticket is about.)"""
    gate = _GatedProvider()
    monkeypatch.setattr(llm_client, "complete", gate.complete)

    async def scenario():
        import anyio.to_thread
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = 1  # the whole default pool: one worker
        async with _client() as ac:
            slow = asyncio.create_task(ac.post(
                f"/api/campaign/{CAMP}/lore/name",
                json={"culture": "shadian", "count": 3}))
            try:
                await gate.wait_entered(1)
                started = time.monotonic()
                r = await ac.get("/api/health")
                elapsed = time.monotonic() - started
                assert r.status_code == 200, r.text
                assert elapsed < ANSWER_BOUND_S, (
                    f"health took {elapsed:.2f}s behind an in-flight "
                    "completion — the quick route stalled on the "
                    "default pool")
            finally:
                gate.release.set()
            resp = await slow
            assert resp.status_code == 200, resp.text
            assert resp.json()["names"] == ["Ashenvale", "Briarholt",
                                            "Corvinth"]

    asyncio.run(scenario())


def test_saturated_llm_pool_refuses_with_the_documented_503(
        tmp_spine_root, monkeypatch):
    """LLM_EXEC_WORKERS concurrent completions fill the dedicated pool;
    the next request on EACH route answers 503 with LLM_POOL_BUSY_DETAIL
    immediately — while the first requests are still in flight — instead
    of queueing silently behind them. The in-flight requests then finish
    normally once the provider is released."""
    gate = _GatedProvider()
    monkeypatch.setattr(llm_client, "complete", gate.complete)

    async def scenario():
        async with _client() as ac:
            first = asyncio.create_task(ac.post(
                f"/api/campaign/{CAMP}/lore/name",
                json={"culture": "shadian", "count": 3}))
            second = asyncio.create_task(ac.post(
                f"/api/campaign/{CAMP}/world-options",
                json={"premise": "a frozen north held by dwarves"}))
            await gate.wait_entered(LLM_EXEC_WORKERS)
            busy_name = asyncio.create_task(ac.post(
                f"/api/campaign/{CAMP}/lore/name",
                json={"culture": "shadian", "count": 3}))
            busy_opts = asyncio.create_task(ac.post(
                f"/api/campaign/{CAMP}/world-options",
                json={"premise": "an archipelago of pirates"}))
            try:
                r_name = await asyncio.wait_for(busy_name, ANSWER_BOUND_S)
                r_opts = await asyncio.wait_for(busy_opts, ANSWER_BOUND_S)
                assert r_name.status_code == 503, r_name.text
                assert r_opts.status_code == 503, r_opts.text
                assert r_name.json()["error"] == LLM_POOL_BUSY_DETAIL
                assert r_opts.json()["error"] == LLM_POOL_BUSY_DETAIL
            finally:
                gate.release.set()
            for resp in await asyncio.gather(first, second):
                assert resp.status_code == 200, resp.text

    asyncio.run(scenario())


def test_cancelled_request_keeps_slot_held_until_worker_finishes(
        tmp_spine_root, monkeypatch):
    """If a client disconnects and cancels its awaiting coroutine while
    llm_client.complete() is still running on a pool worker, the slot
    must stay held until that worker actually returns — otherwise a new
    request could acquire the semaphore and queue silently behind the
    still-busy worker instead of receiving the honest 503."""
    gate = _GatedProvider()
    monkeypatch.setattr(llm_client, "complete", gate.complete)

    async def scenario():
        async with _client() as ac:
            first = asyncio.create_task(ac.post(
                f"/api/campaign/{CAMP}/lore/name",
                json={"culture": "shadian", "count": 3}))
            second = asyncio.create_task(ac.post(
                f"/api/campaign/{CAMP}/world-options",
                json={"premise": "a frozen north held by dwarves"}))
            await gate.wait_entered(LLM_EXEC_WORKERS)
            first.cancel()
            try:
                await first
            except asyncio.CancelledError:
                pass
            try:
                r_busy = await asyncio.wait_for(
                    ac.post(f"/api/campaign/{CAMP}/lore/name",
                            json={"culture": "shadian", "count": 3}),
                    ANSWER_BOUND_S)
                assert r_busy.status_code == 503, r_busy.text
                assert r_busy.json()["error"] == LLM_POOL_BUSY_DETAIL
            finally:
                gate.release.set()
            r_second = await second
            assert r_second.status_code == 200, r_second.text

    asyncio.run(scenario())

"""LOAD / STRESS (mock LLM): many concurrent sessions on one server. Asserts correctness under concurrency and bounded latency."""
import asyncio
import statistics
import time

import httpx
import pytest

from tests.conftest import chat, text_of, types

pytestmark = pytest.mark.db
FAQ = "What happens if my payment fails?"
HERO = "I want to cancel my annual plan and get a refund. My email is pro@demo.test and my PIN is 2222."


async def one_user(base, msg):
    async with httpx.AsyncClient(base_url=base, timeout=60) as c:
        j = (await c.post("/v1/sessions")).json()
        s = {"id": j["session_id"], "headers": {"Authorization": f"Bearer {j['token']}"}}
        t0 = time.perf_counter()
        ev, _ = await chat(c, s, msg)
        return time.perf_counter() - t0, ev, s


async def test_60_concurrent_sessions_all_complete_correctly(api_url):
    msgs = [HERO if i % 3 == 0 else FAQ for i in range(60)]
    res = await asyncio.gather(*(one_user(api_url, m) for m in msgs))
    for (_, ev, _), m in zip(res, msgs, strict=True):
        assert types(ev)[-1] == "done" and text_of(ev), "every turn finishes with an answer"
        if m == HERO:  # tool loop ran for the right session, not a neighbour's
            assert "tool_result" in types(ev)
    lat = sorted(r[0] for r in res)
    p95 = lat[int(len(lat) * 0.95) - 1]
    print(f"\n60 concurrent: p50={statistics.median(lat):.2f}s p95={p95:.2f}s max={lat[-1]:.2f}s")
    assert p95 < 25, "p95 under a 60-way burst stays bounded"
    ids = {r[2]["id"] for r in res}
    assert len(ids) == 60


async def test_sessions_are_isolated_under_concurrency(api_url):
    """Verify in one session must never leak identity into another running at the same time."""
    res = await asyncio.gather(*(one_user(api_url, HERO if i % 2 else FAQ) for i in range(20)))
    async with httpx.AsyncClient(base_url=api_url, timeout=30) as c:
        for (_, _, s), i in zip(res, range(20), strict=True):
            j = (await c.get(f"/v1/sessions/{s['id']}/messages", headers=s["headers"])).json()
            assert j["identity"]["verified"] is (i % 2 == 1)


async def test_mass_client_disconnects_do_not_wedge_the_server(api_url):
    async def rude(i):
        async with httpx.AsyncClient(base_url=api_url, timeout=30) as c:
            j = (await c.post("/v1/sessions")).json()
            h = {"Authorization": f"Bearer {j['token']}"}
            async with c.stream("POST", "/v1/chat/stream", json={"session_id": j["session_id"], "message": "[[scenario:slow]] go"}, headers=h) as r:
                async for _ in r.aiter_lines():
                    break  # hang up after the first line
    await asyncio.gather(*(rude(i) for i in range(40)))
    await asyncio.sleep(2)  # grace period elapses -> turns cancelled
    async with httpx.AsyncClient(base_url=api_url, timeout=30) as c:
        assert (await c.get("/readyz")).status_code == 200
        _, ev, _ = await one_user(api_url, FAQ)
        assert types(ev)[-1] == "done"  # still serving real turns afterwards
        assert (await c.get("/healthz")).json() == {"ok": True}


async def test_health_endpoints_handle_a_300_request_burst(api_url):
    async with httpx.AsyncClient(base_url=api_url, timeout=30, limits=httpx.Limits(max_connections=100)) as c:
        rs = await asyncio.gather(*(c.get("/healthz") for _ in range(300)))
    assert all(r.status_code == 200 for r in rs)


async def test_soak_sustained_load_no_errors_no_latency_drift(api_url):
    """~20 s of steady traffic (waves of 8): zero failures, and late-wave latency doesn't balloon vs early waves (leak/queue-growth canary)."""
    waves, size = [], 8
    deadline = time.perf_counter() + 20
    while time.perf_counter() < deadline:
        res = await asyncio.gather(*(one_user(api_url, HERO if i % 4 == 0 else FAQ) for i in range(size)))
        for _, ev, _ in res:
            assert types(ev)[-1] == "done" and text_of(ev)
        waves.append(statistics.median(r[0] for r in res))
    assert len(waves) >= 3
    k = max(1, len(waves) // 3)
    early, late = statistics.mean(waves[:k]), statistics.mean(waves[-k:])
    print(f"\nsoak: {len(waves)} waves, early={early:.2f}s late={late:.2f}s")
    assert late < early * 2.5 + 0.5, "latency must not drift upward under sustained load"
    async with httpx.AsyncClient(base_url=api_url, timeout=30) as c:
        s = (await c.get("/v1/stats")).json()
        assert s["turns"] >= len(waves) * size

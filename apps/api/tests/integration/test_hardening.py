"""Abuse protection + security headers on a real server with deliberately tiny limits."""
import json

import httpx
import pytest
import websockets

from app.main import create_app
from tests.conftest import _Server, chat, make_settings

pytestmark = pytest.mark.db
FAQ = "What happens if my payment fails?"


@pytest.fixture
def tight(mock_url, db_ready):
    def make(**kw):
        srv = _Server(create_app(make_settings(mock_url, **kw)))
        return srv, srv.start_and_wait()
    servers = []

    def factory(**kw):
        srv, url = make(**kw)
        servers.append(srv)
        return url
    yield factory
    for s in servers:
        s.stop()


async def new_session(c):
    j = (await c.post("/v1/sessions")).json()
    return {"id": j["session_id"], "headers": {"Authorization": f"Bearer {j['token']}"}}


async def test_security_headers_on_every_response(client):
    r = await client.get("/healthz")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    e = await client.get("/v1/sessions/x/messages")  # error responses too
    assert e.status_code in (401, 403, 404, 422) and e.headers["x-content-type-options"] == "nosniff"


async def test_chat_rate_limit_returns_429_with_retry_after(tight):
    url = tight(rate_chat_per_min=2)
    async with httpx.AsyncClient(base_url=url, timeout=30) as c:
        s = await new_session(c)
        for _ in range(2):
            await chat(c, s, FAQ)
        r = await c.post("/v1/chat/stream", json={"session_id": s["id"], "message": FAQ}, headers=s["headers"])
        assert r.status_code == 429
        assert int(r.headers["retry-after"]) >= 1
        assert "too many requests" in r.json()["error"]["message"]


async def test_session_creation_is_rate_limited(tight):
    url = tight(rate_session_per_min=3)
    async with httpx.AsyncClient(base_url=url, timeout=30) as c:
        codes = [(await c.post("/v1/sessions")).status_code for _ in range(5)]
    assert codes == [201, 201, 201, 429, 429]


async def test_global_daily_budget_stops_llm_spend_but_not_the_site(tight):
    url = tight(daily_turn_budget=1)
    async with httpx.AsyncClient(base_url=url, timeout=30) as c:
        s = await new_session(c)
        await chat(c, s, FAQ)
        r = await c.post("/v1/chat/stream", json={"session_id": s["id"], "message": FAQ}, headers=s["headers"])
        assert r.status_code == 429 and "daily capacity" in r.json()["error"]["message"]
        assert (await c.get("/healthz")).status_code == 200  # the rest of the app stays up
        assert (await c.get(f"/v1/sessions/{s['id']}/messages", headers=s["headers"])).status_code == 200


async def test_voice_turns_count_against_the_same_limit(tight):
    url = tight(rate_chat_per_min=1)
    async with httpx.AsyncClient(base_url=url, timeout=30) as c:
        s = await new_session(c)
    tok = s["headers"]["Authorization"].split()[1]
    async with websockets.connect(url.replace("http", "ws") + f"/v1/voice?token={tok}") as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "text", "text": FAQ}))
        while json.loads(await ws.recv()).get("type") != "answer":
            pass
        await ws.send(json.dumps({"type": "text", "text": FAQ}))
        while (m := json.loads(await ws.recv()))["type"] != "error":
            pass
        assert m["retry_after"] >= 1


async def test_x_forwarded_for_is_ignored_unless_trusted(tight):
    url = tight(rate_session_per_min=2)  # trust_proxy off: spoofed XFF must not mint new buckets
    async with httpx.AsyncClient(base_url=url, timeout=30) as c:
        codes = [(await c.post("/v1/sessions", headers={"X-Forwarded-For": f"9.9.9.{i}"})).status_code for i in range(4)]
    assert codes == [201, 201, 429, 429]
    url2 = tight(rate_session_per_min=1, trust_proxy=True)
    async with httpx.AsyncClient(base_url=url2, timeout=30) as c:
        a = (await c.post("/v1/sessions", headers={"X-Forwarded-For": "1.1.1.1"})).status_code
        b = (await c.post("/v1/sessions", headers={"X-Forwarded-For": "2.2.2.2"})).status_code
        again = (await c.post("/v1/sessions", headers={"X-Forwarded-For": "1.1.1.1, 10.0.0.1"})).status_code
    assert (a, b, again) == (201, 201, 429)

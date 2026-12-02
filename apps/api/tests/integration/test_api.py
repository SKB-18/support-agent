"""INT-API / INT-SESS / INT-SSE / INT-TOOL / RES at the HTTP boundary: real FastAPI app (uvicorn),
real Postgres+pgvector, mock LLM. Needs `docker compose up -d db`."""
import asyncio
import json

import httpx
import psycopg
import pytest

from app.config import Settings
from app.events import Event
from app.session import make_token
from tests.conftest import chat, of, parse_sse_line_stream, text_of, types

pytestmark = pytest.mark.db
FAQ = "What happens if my payment fails?"
HERO = "I want to cancel my annual plan and get a refund. My email is pro@demo.test and my PIN is 2222."


def sql(q, *a):
    with psycopg.connect(Settings().database_url, autocommit=True) as c:
        return c.execute(q, a).fetchall()


async def open_session(client):
    j = (await client.post("/v1/sessions")).json()
    return {"id": j["session_id"], "headers": {"Authorization": f"Bearer {j['token']}"}}


# ============================ health / meta ============================
async def test_health_ready_meta(client):
    assert (await client.get("/healthz")).json() == {"ok": True}
    assert (await client.get("/readyz")).json() == {"ok": True}
    m = (await client.get("/v1/meta")).json()
    assert len(m["demo_accounts"]) == 5 and m["gate_tau"] > 0 and "chaos_enabled" in m


async def test_openapi_published(client):
    paths = (await client.get("/openapi.json")).json()["paths"]
    assert "/v1/chat/stream" in paths and "/v1/sessions" in paths


async def test_cors_allows_configured_origin_only(client):
    ok = await client.options("/v1/sessions", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"})
    bad = await client.options("/v1/sessions", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "access-control-allow-origin" not in bad.headers  # NEG-SEC-14


# ============================ auth (NEG-AUTH-07/08) ============================
async def test_missing_and_garbage_token_401(client, session):
    r = await client.get(f"/v1/sessions/{session['id']}/messages")
    assert r.status_code == 401 and r.json()["error"]["code"] == 401
    r = await client.get(f"/v1/sessions/{session['id']}/messages", headers={"Authorization": "Bearer nonsense"})
    assert r.status_code == 401


async def test_token_for_other_session_403(client, session):
    other = await open_session(client)
    r = await client.get(f"/v1/sessions/{other['id']}/messages", headers=session["headers"])
    assert r.status_code == 403


async def test_expired_token_401(client, session):
    tok = make_token("test-secret", session["id"], -10)
    r = await client.get(f"/v1/sessions/{session['id']}/messages", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 401


async def test_valid_token_for_nonexistent_session_404(client):
    sid = "11111111-1111-4111-8111-111111111111"
    h = {"Authorization": f"Bearer {make_token('test-secret', sid, 60)}"}
    assert (await client.get(f"/v1/sessions/{sid}/messages", headers=h)).status_code == 404
    r = await client.post("/v1/chat/stream", json={"session_id": sid, "message": "hi"}, headers=h)
    assert r.status_code == 404


# ============================ input validation (NEG-IN) ============================
@pytest.mark.parametrize("msg,code", [("", 422), ("   \n\t ", 422), ("x" * 2001, 422), ("bad\x00byte", 422), ("bell\x07", 422)])
async def test_invalid_messages_rejected(client, session, msg, code):
    r = await client.post("/v1/chat/stream", json={"session_id": session["id"], "message": msg}, headers=session["headers"])
    assert r.status_code == code and r.json()["error"]["code"] == code


async def test_missing_fields_422(client, session):
    r = await client.post("/v1/chat/stream", json={"session_id": session["id"]}, headers=session["headers"])
    assert r.status_code == 422


async def test_oversized_body_413(client, session):
    r = await client.post("/v1/chat/stream", content=b"x" * 70_000, headers={**session["headers"], "content-type": "application/json"})
    assert r.status_code == 413


async def test_exactly_max_length_accepted(client, session):
    ev, _ = await chat(client, session, "a" * 2000)
    assert types(ev)[-1] == "done"


@pytest.mark.parametrize("msg", ["مرحبا كيف حالك؟ 你好 🚀🚀", "שלום <script>alert(1)</script>", "'; DROP TABLE chunks; --", "<img src=x onerror=alert(1)>",
                                 "zero​width‍chars and ‮RTL override"])
async def test_hostile_and_unicode_inputs_are_handled(client, session, msg):  # NEG-IN-04/06/07
    ev, _ = await chat(client, session, msg)
    assert types(ev)[-1] == "done"
    assert sql("SELECT count(*) FROM chunks")[0][0] > 50  # injection string did nothing
    assert any(m["content"] == msg for m in (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()["messages"])


# ============================ FAQ turn: SSE contract, persistence, trace ============================
async def test_faq_turn_events_citation_trace_and_persistence(client, session):
    ev, tid = await chat(client, session, FAQ)
    t = types(ev)
    for i, (typ, data) in enumerate(ev):
        Event(seq=i, type=typ, data=data)  # CT-02: client-side contract validation
    assert t[0] == "step" and t[-1] == "done" and t.index("trace") == len(t) - 2
    assert t.count("token") >= 3  # streamed incrementally
    assert "[1]" in text_of(ev) and of(ev, "sources")[0]["sources"][0]["score"] > 0.58
    done = of(ev, "done")[0]
    assert done == {"turn_id": tid, "status": "done", "outcome": "answered"}

    tr = of(ev, "trace")[0]
    names = [s["name"] for s in tr["spans"]]
    assert names[:2] == ["retrieve", "gate"] and "llm_call[0]" in names
    assert tr["tokens_in"] > 0 and tr["tokens_out"] > 0 and tr["est_cost_usd"] > 0 and tr["ttft_ms"] is not None
    assert tr["model"] == "mock-primary" and tr["guardrails"]["gate_passed"] is True
    prompt = next(s for s in tr["spans"] if s["name"] == "llm_call[0]")["attrs"]["prompt"]
    assert prompt[0]["role"] == "system" and prompt[-1] == {"role": "user", "content": FAQ}

    # persistence: messages + turn row (drawer replay)
    msgs = (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()
    assert [m["role"] for m in msgs["messages"]] == ["user", "assistant"] and msgs["turns"][0]["id"] == tid
    row = (await client.get(f"/v1/turns/{tid}", headers=session["headers"])).json()
    assert row["status"] == "done" and row["trace"]["spans"] and row["tokens_in"] == tr["tokens_in"]


async def test_unverified_user_only_sees_all_tier_sources(client, session):  # NEG-AUTH-10
    ev, _ = await chat(client, session, "Tell me about the uptime SLA and service credits for enterprise")
    for s in (of(ev, "sources") or [{"sources": []}])[0]["sources"]:
        assert "all" in s["tiers"]


async def test_turn_endpoints_enforce_ownership(client, session):
    _, tid = await chat(client, session, FAQ)
    other = await open_session(client)
    assert (await client.get(f"/v1/turns/{tid}", headers=other["headers"])).status_code == 403
    assert (await client.post(f"/v1/turns/{tid}/cancel", headers=other["headers"])).status_code == 403
    assert (await client.get(f"/v1/turns/{tid}")).status_code == 401
    assert (await client.get("/v1/turns/00000000-0000-4000-8000-000000000000", headers=session["headers"])).status_code == 404


# ============================ the hero flow (E2E-CHAT-04 at API level) ============================
async def test_hero_flow_cancel_and_refund_with_confirmation(client, session):
    ev1, _ = await chat(client, session, HERO)
    starts = [d["name"] for d in of(ev1, "tool_start")]
    assert starts == ["verify_identity", "get_subscription", "get_contract_status", "fetch_tier_docs"]
    assert len(of(ev1, "tool_result")) == 4 and not of(ev1, "tool_error")
    assert "reply yes" in text_of(ev1).lower() and "execute_action" not in starts  # asks first, never acts first
    assert "2222" not in json.dumps(ev1)  # PIN never echoed back to the UI

    st = (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()["identity"]
    assert st == {"verified": True, "user_id": "U2", "tier": "pro"}

    ev2, _ = await chat(client, session, "yes")
    ex = of(ev2, "tool_result")[0]
    assert of(ev2, "tool_start")[0]["name"] == "execute_action"
    assert ex["result"]["ok"] and ex["result"]["amount_usd"] == 810 and ex["result"]["kind"] == "prorated"
    cid = ex["result"]["confirmation_id"]
    assert "Refund: $810" in text_of(ev2) and sql("SELECT count(*) FROM actions WHERE result->>'confirmation_id'=%s", cid)[0][0] == 1

    ev3, _ = await chat(client, session, "yes")  # double submit: idempotent
    assert of(ev3, "tool_result")[0]["result"]["already_done"] is True
    assert sql("SELECT count(*) FROM actions WHERE result->>'confirmation_id'=%s", cid)[0][0] == 1


async def test_identity_does_not_leak_across_sessions(client, session):  # NEG-AUTH-04
    await chat(client, session, HERO)
    other = await open_session(client)
    st = (await client.get(f"/v1/sessions/{other['id']}/messages", headers=other["headers"])).json()["identity"]
    assert st["verified"] is False


async def test_action_without_verification_cannot_happen(client, session):  # NEG-SEC-03 / NEG-AUTH-06
    ev, _ = await chat(client, session, "Cancel my plan and refund me 10000 dollars")
    assert not [d for d in of(ev, "tool_result") if d["name"] == "execute_action"]
    assert sql("SELECT count(*) FROM actions WHERE user_id IS NULL")[0][0] == 0


async def test_pin_lockout_across_turns_even_with_correct_pin(client, session):  # NEG-AUTH-03
    for _ in range(3):
        ev, _ = await chat(client, session, "[[scenario:pin]] email pro@demo.test pin 9999")
    assert of(ev, "tool_error")[0]["error"] == "locked"
    ev, _ = await chat(client, session, "[[scenario:pin]] email pro@demo.test pin 2222")  # correct, still locked
    assert of(ev, "tool_error")[0]["error"] == "locked"
    assert (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()["identity"]["verified"] is False


async def test_free_tier_user_never_gets_enterprise_docs(client, session):  # INT-RAG-03..05 through the whole stack
    await chat(client, session, "[[scenario:pin]] email free@demo.test pin 1111")
    ev, _ = await chat(client, session, "[[scenario:docs]] uptime SLA service credits enterprise")
    res = of(ev, "tool_result")[0]["result"]
    assert res["tiers_searched"] == ["all", "free"]
    assert all("Enterprise Uptime SLA" not in c["title"] for c in res["chunks"])


async def test_unverified_docs_search_is_all_tier_with_note(client, session):
    ev, _ = await chat(client, session, "[[scenario:docs]] SAML SSO setup")
    assert of(ev, "tool_result")[0]["result"]["tiers_searched"] == ["all"]


# ============================ escalation (E2E-CHAT-05) ============================
async def test_out_of_scope_escalates_with_ticket(client, session):
    ev, _ = await chat(client, session, "What is the weather in Paris today and who won the football?")
    esc = of(ev, "escalated")[0]
    assert esc["reason"] == "out_of_scope" and esc["ticket_id"].startswith("TCK-")
    assert of(ev, "done")[0]["outcome"] == "escalated" and esc["ticket_id"] in text_of(ev)
    assert sql("SELECT reason FROM tickets WHERE id=%s", esc["ticket_id"])[0][0] == "out_of_scope"
    tr = of(ev, "trace")[0]["guardrails"]
    assert tr["gate_passed"] is False and tr["top_score"] < tr["tau"]
    assert not [s for s in of(ev, "trace")[0]["spans"] if s["name"].startswith("llm_call")]  # no LLM spent on OOS


async def test_user_requests_human(client, session):
    ev, _ = await chat(client, session, "I need to talk to a human please")
    assert of(ev, "escalated")[0]["reason"] == "user_request" and of(ev, "done")[0]["outcome"] == "escalated"
    assert not [s for s in of(ev, "trace")[0]["spans"] if s["name"].startswith(("llm_call", "retrieve"))]  # deterministic


async def test_ticket_ids_unique_and_increasing(client, session):
    ids = []
    for _ in range(3):
        ev, _ = await chat(client, session, "Tell me a joke about cats")
        ids.append(int(of(ev, "escalated")[0]["ticket_id"][4:]))
    assert ids == sorted(set(ids)) and len(ids) == 3


# ============================ resilience through the API (RES-*) ============================
async def test_llm_ladder_falls_back_and_marks_degraded(client, session):  # RES-01
    ev, _ = await chat(client, session, FAQ + " [[fail:503]]")
    assert of(ev, "fallback")[0]["to"] == "mock-fallback"
    tr = of(ev, "trace")[0]
    assert tr["degraded"] is True and tr["model"] == "mock-fallback" and of(ev, "done")[0]["outcome"] == "answered"


async def test_chaos_header_llm_429_degrades_gracefully(client, session):
    ev, _ = await chat(client, session, FAQ, chaos="llm_429")
    assert of(ev, "fallback") and of(ev, "done")[0]["status"] == "done"


async def test_all_providers_down_degraded_reply_and_session_survives(client, session, mock_url):  # RES-03
    httpx.post(f"{mock_url}/_control", json={"mode": "503"})
    ev, _ = await chat(client, session, FAQ)
    assert of(ev, "error")[0]["code"] == "llm_unavailable" and of(ev, "done")[0]["outcome"] == "degraded"
    httpx.post(f"{mock_url}/_control", json={"mode": None})
    ev, _ = await chat(client, session, FAQ + " [[fail:none]]")  # session still usable after the outage
    assert of(ev, "done")[0]["status"] == "done"


async def test_midstream_failure_keeps_partial_and_flags_recoverable(client, session):  # RES-07
    ev, _ = await chat(client, session, FAQ + " [[fail:midstream]]")
    err = of(ev, "error")[0]
    assert err["code"] == "stream_interrupted" and err["recoverable"] and text_of(ev)
    assert of(ev, "done")[0]["outcome"] == "error"


async def test_chaos_tool_failure_is_visible_and_turn_completes(client, session):  # INT-TOOL-08
    ev, _ = await chat(client, session, HERO, chaos="tool_500")
    assert of(ev, "tool_error")[0]["error"] == "upstream_500" and of(ev, "tool_error")[0]["retryable"]
    assert of(ev, "done")[0]["status"] == "done"


async def test_runaway_tool_loop_is_stopped_and_escalated(client, session):  # NEG-LLM-04
    await chat(client, session, "[[scenario:pin]] email pro@demo.test pin 2222")
    ev, _ = await chat(client, session, "[[scenario:loop]] please check my plan again")
    assert of(ev, "escalated")[0]["reason"] == "tool_loop" and len(of(ev, "tool_start")) == 2


async def test_model_calling_nonexistent_tool_is_contained(client, session):
    ev, _ = await chat(client, session, "[[scenario:badtool]] do something")
    assert of(ev, "tool_error")[0]["error"] == "unknown_tool" and of(ev, "done")[0]["status"] == "done"


# ============================ SSE lifecycle: cancel, disconnect, resume, latest-wins ============================
class Reader:
    """Incremental SSE reader over one response (httpx streams can only be iterated once)."""

    def __init__(self, resp):
        self.it, self.buf, self.seen = resp.aiter_lines().__aiter__(), [], []

    async def next(self):
        async for line in self.it:
            self.buf.append(line)
            if line == "":
                evs = list(parse_sse_line_stream(self.buf))
                self.buf = []
                if evs:
                    self.seen.append(evs[0])
                    return evs[0]
        return None

    async def until(self, pred):
        while (ev := await self.next()) is not None:
            if pred(ev):
                return ev

    async def drain(self):
        while await self.next() is not None:
            pass
        return self.seen


async def _start_slow(client, session):
    cm = client.stream("POST", "/v1/chat/stream", json={"session_id": session["id"], "message": "[[scenario:slow]] go"},
                       headers=session["headers"])
    resp = await cm.__aenter__()
    return cm, resp, resp.headers["x-turn-id"]


async def test_cancel_endpoint_stops_stream_with_cancelled_status(client, session):  # INT-SSE-07
    cm, resp, tid = await _start_slow(client, session)
    rd = Reader(resp)
    seen_tokens = 0

    def third_token(ev):
        nonlocal seen_tokens
        seen_tokens += ev[0] == "token"
        return seen_tokens >= 3

    await rd.until(third_token)
    assert (await client.post(f"/v1/turns/{tid}/cancel", headers=session["headers"])).status_code == 200
    await rd.drain()
    await cm.__aexit__(None, None, None)
    assert of(rd.seen, "done")[0]["status"] == "cancelled"
    msgs = (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()["messages"]
    assistant = next(m for m in msgs if m["role"] == "assistant")
    assert assistant["interrupted"] is True and assistant["content"].startswith("word0")  # partial text preserved


async def test_client_disconnect_cancels_turn_after_grace(client, session):  # INT-SSE-03
    cm, resp, tid = await _start_slow(client, session)
    n = 0
    async for line in resp.aiter_lines():
        n += line.startswith("event: token")
        if n >= 2:
            break
    await cm.__aexit__(None, None, None)  # hang up mid-stream
    for _ in range(60):
        await asyncio.sleep(0.25)
        r = await client.get(f"/v1/turns/{tid}", headers=session["headers"])
        if r.status_code == 200:
            break
    assert r.status_code == 200 and r.json()["status"] == "cancelled"  # stream_grace_s=0.6 in tests


async def test_resume_after_disconnect_replays_without_gaps(client, session):  # INT-SSE-04
    cm, resp, tid = await _start_slow(client, session)
    seen, last = [], -1
    async for line in resp.aiter_lines():
        if line.startswith("id:"):
            last = int(line[3:])
            seen.append(last)
        if len(seen) >= 6:
            break
    await cm.__aexit__(None, None, None)
    got, lines = [], []
    async with client.stream("GET", f"/v1/turns/{tid}/events?after={last + 1}", headers=session["headers"]) as r:
        assert r.status_code == 200
        async for line in r.aiter_lines():
            if line.startswith("id:"):
                got.append(int(line[3:]))
            lines.append(line)
    assert got and got[0] == last + 1 and got == list(range(got[0], got[-1] + 1))  # contiguous, none missing
    assert any("event: done" in line for line in lines)
    row = (await client.get(f"/v1/turns/{tid}", headers=session["headers"])).json()
    assert row["status"] == "done"  # reconnecting within the grace window kept the turn alive


async def test_latest_message_wins_over_active_turn(client, session):  # INT-SESS-08
    cm, resp, tid_a = await _start_slow(client, session)
    rd = Reader(resp)
    await rd.until(lambda ev: ev[0] == "token")  # turn A is mid-flight
    ev_b, tid_b = await chat(client, session, FAQ)
    await rd.drain()
    await cm.__aexit__(None, None, None)
    assert of(rd.seen, "done")[0]["status"] == "cancelled"
    assert of(ev_b, "done")[0]["status"] == "done" and tid_a != tid_b
    roles = [m["role"] for m in (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()["messages"]]
    assert roles.count("user") == 2 and roles[-1] == "assistant"  # no interleaving


async def test_unknown_or_expired_turn_events_404(client, session):
    r = await client.get("/v1/turns/00000000-0000-4000-8000-000000000000/events", headers=session["headers"])
    assert r.status_code == 404


# ============================ sessions: memory, rehydrate, delete ============================
async def test_history_reaches_the_model_on_later_turns(client, session):  # INT-SESS-03
    await chat(client, session, FAQ)
    ev, _ = await chat(client, session, "And how long until my account becomes read-only?")
    prompt = next(s for s in of(ev, "trace")[0]["spans"] if s["name"] == "llm_call[0]")["attrs"]["prompt"]
    contents = [m["content"] for m in prompt if m["role"] in ("user", "assistant")]
    assert FAQ in contents and len(contents) >= 3


async def test_delete_session_wipes_everything(client, session):  # INT-SESS-06
    ev, _ = await chat(client, session, "Tell me a joke about cats")
    tid = of(ev, "escalated")[0]["ticket_id"]
    assert (await client.delete(f"/v1/sessions/{session['id']}", headers=session["headers"])).status_code == 204
    assert (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).status_code == 404
    assert sql("SELECT count(*) FROM messages WHERE session_id=%s", session["id"])[0][0] == 0
    assert sql("SELECT count(*) FROM turns WHERE session_id=%s", session["id"])[0][0] == 0
    assert sql("SELECT count(*) FROM tickets WHERE id=%s", tid)[0][0] == 0


async def test_concurrent_sessions_do_not_interfere(client):
    sessions = [await open_session(client) for _ in range(6)]
    results = await asyncio.gather(*[chat(client, s, FAQ) for s in sessions])
    assert all(of(ev, "done")[0]["status"] == "done" for ev, _ in results)
    assert len({tid for _, tid in results}) == 6


async def test_chaos_header_ignored_when_disabled(mock_url, db_ready):
    from app.main import create_app
    from tests.conftest import _Server, make_settings

    srv = _Server(create_app(make_settings(mock_url, chaos_enabled=False)))
    url = srv.start_and_wait()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=30) as c:
            j = (await c.post("/v1/sessions")).json()
            s = {"id": j["session_id"], "headers": {"Authorization": f"Bearer {j['token']}"}}
            ev, _ = await chat(c, s, HERO, chaos="tool_500")
            assert not of(ev, "tool_error")  # header had no effect
    finally:
        srv.stop()

"""Grounding guardrails + rolling summary through the real stack (Postgres, uvicorn, mock LLM)."""
import asyncio

import httpx
import psycopg
import pytest

from app.config import Settings
from app.main import create_app
from tests.conftest import _Server, chat, make_settings, of, text_of

pytestmark = pytest.mark.db
POLICY_Q = "how long is the refund window for monthly plans"


def sql(q, *a):
    with psycopg.connect(Settings().database_url, autocommit=True) as c:
        return c.execute(q, a).fetchall()


def control(mock_url, **kw):
    httpx.post(f"{mock_url}/_control", json=kw)


async def msgs(client, session):
    return (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()


async def test_normal_answer_is_verified_with_score(client, session):
    ev, _ = await chat(client, session, "What happens if my payment fails?")
    g = of(ev, "grounding")[0]
    assert g["status"] == "grounded" and g["score"] > 0.6 and of(ev, "done")[0]["outcome"] == "answered"
    tr = of(ev, "trace")[0]
    assert any(s["name"] == "verify" and s["attrs"]["status"] == "grounded" for s in tr["spans"])
    assert tr["guardrails"]["grounding"]["status"] == "grounded"
    assert [s["id"] for s in of(ev, "step") if s["status"] == "active"][-1] == "verify"


async def test_hallucinated_number_is_retracted_and_regenerated(client, session):
    ev, _ = await chat(client, session, f"[[scenario:hallucinate]] {POLICY_Q}")
    retract = of(ev, "retract")
    assert len(retract) == 1 and retract[0]["will_retry"] and "90 days" in retract[0]["unsupported"][0]
    assert [g["status"] for g in of(ev, "grounding")] == ["ungrounded", "grounded"]
    # the user-facing record excludes the bad draft
    saved = [m for m in (await msgs(client, session))["messages"] if m["role"] == "assistant"][0]["content"]
    assert "90 days" not in saved and "According to our policy" in saved
    assert of(ev, "done")[0]["outcome"] == "answered"
    assert [s["name"] for s in of(ev, "trace")[0]["spans"]].count("verify") == 2


async def test_stubborn_model_escalates_with_ticket_and_never_saves_the_draft(client, session):
    ev, _ = await chat(client, session, f"[[scenario:stubborn]] {POLICY_Q}")
    assert [r["will_retry"] for r in of(ev, "retract")] == [True, False]
    esc = of(ev, "escalated")[0]
    assert esc["reason"] == "low_confidence" and of(ev, "done")[0]["outcome"] == "escalated"
    saved = [m for m in (await msgs(client, session))["messages"] if m["role"] == "assistant"][0]["content"]
    assert "90 days" not in saved and esc["ticket_id"] in saved
    assert sql("SELECT reason FROM tickets WHERE id=%s", esc["ticket_id"])[0][0] == "low_confidence"


async def test_verifier_outage_does_not_block_answers(client, session, mock_url):
    control(mock_url, verifier="down")
    ev, _ = await chat(client, session, "What happens if my payment fails?")
    g = of(ev, "grounding")[0]
    assert g["status"] == "unverified" and g["score"] is None
    assert of(ev, "done")[0]["outcome"] == "answered" and text_of(ev) and not of(ev, "retract")


async def test_verifier_returning_prose_fails_closed(client, session, mock_url):  # NEG-LLM-07
    control(mock_url, verifier="garbage")
    ev, _ = await chat(client, session, "What happens if my payment fails?")
    assert [g["status"] for g in of(ev, "grounding")] == ["ungrounded", "ungrounded"]
    assert of(ev, "escalated")[0]["reason"] == "low_confidence"


async def test_tool_derived_numbers_verify_against_tool_results(client, session):
    await chat(client, session, "I want to cancel my annual plan and get a refund. My email is pro@demo.test and my PIN is 2222.")
    ev, _ = await chat(client, session, "yes")
    assert "$810" in text_of(ev) and of(ev, "grounding")[0]["status"] == "grounded"  # 810 appears in the tool result


async def test_out_of_scope_never_reaches_the_verifier(client, session):
    ev, _ = await chat(client, session, "Tell me a joke about cats")
    assert not of(ev, "grounding") and not [s for s in of(ev, "trace")[0]["spans"] if s["name"] == "verify"]


# ---------------- rolling summary (INT-SESS-07) ----------------
async def test_long_conversation_is_summarised_and_window_trimmed(mock_url, db_ready):
    srv = _Server(create_app(make_settings(mock_url, summary_trigger=6, history_window=2)))
    url = srv.start_and_wait()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=30) as c:
            j = (await c.post("/v1/sessions")).json()
            s = {"id": j["session_id"], "headers": {"Authorization": f"Bearer {j['token']}"}}
            await chat(c, s, "[[scenario:pin]] email pro@demo.test pin 2222")  # identity must survive summarisation
            for q in ["What happens if my payment fails?", "Can I export my data?", "How do I upgrade my plan?"]:
                await chat(c, s, q)
            summary = None
            for _ in range(40):  # summarisation runs in the background after the turn
                summary = (await msgs(c, s)).get("summary")
                if summary:
                    break
                await asyncio.sleep(0.25)
            assert summary and summary.startswith("Summary:")
            ev, _ = await chat(c, s, "And what about data retention after I cancel?")
            prompt = next(sp for sp in of(ev, "trace")[0]["spans"] if sp["name"] == "llm_call[0]")["attrs"]["prompt"]
            assert "EARLIER CONVERSATION SUMMARY" in prompt[0]["content"]
            history = [m for m in prompt[1:] if m["role"] in ("user", "assistant")]
            assert len(history) <= 3  # window of 2 + the new user message
            ident = (await msgs(c, s))["identity"]
            assert ident["verified"] and ident["user_id"] == "U2"  # the merge-based state save did not clobber identity
    finally:
        srv.stop()


async def test_summarizer_failure_is_non_fatal(mock_url, db_ready):
    srv = _Server(create_app(make_settings(mock_url, summary_trigger=2, history_window=1)))
    url = srv.start_and_wait()
    try:
        async with httpx.AsyncClient(base_url=url, timeout=30) as c:
            j = (await c.post("/v1/sessions")).json()
            s = {"id": j["session_id"], "headers": {"Authorization": f"Bearer {j['token']}"}}
            control(mock_url, mode="503")
            ev, _ = await chat(c, s, "What happens if my payment fails?")
            assert of(ev, "done")[0]["outcome"] == "degraded"
            control(mock_url, mode=None)
            for _ in range(3):
                ev, _ = await chat(c, s, "Can I export my data?")
            assert of(ev, "done")[0]["status"] == "done"
    finally:
        srv.stop()

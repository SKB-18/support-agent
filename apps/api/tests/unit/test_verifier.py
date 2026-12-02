"""Verifier + the agent's grounding behaviour (UT-GATE-05..07, NEG-LLM-06/07, retract/regenerate/escalate)."""
import json

import pytest

from app.providers import AllProvidersDown
from app.verifier import parse_verdict, verify
from tests.unit.test_agent import FakeLLM, T, call, deps, go, say

OK = [{"text": "Refunds within 30 days.", "supported": True, "source": "[1]"}]
BAD = [{"text": "Refunds within 90 days.", "supported": False, "source": None}]
Q = "How long is the refund window for annual plans?"


# ---------------- parse_verdict ----------------
@pytest.mark.parametrize("raw,expected_len", [
    ('{"claims":[{"text":"a","supported":true,"source":"[1]"}]}', 1),
    ('Sure! ```json\n{"claims":[{"text":"a","supported":false}]}\n``` hope that helps', 1),
    ('{"claims":[]}', 0),
])
def test_parse_verdict_accepts_wrapped_json(raw, expected_len):
    assert len(parse_verdict(raw)) == expected_len


@pytest.mark.parametrize("raw", ["", "looks fine to me", "{not json}", '{"claims":"yes"}', '{"claims":[{"text":"a"}]}',
                                 '{"claims":[1,2]}', '{"other":[]}'])
def test_parse_verdict_rejects_junk(raw):
    assert parse_verdict(raw) is None


# ---------------- verify() ----------------
async def test_verify_grounded_and_ungrounded():
    v = await verify(FakeLLM(verdicts=[OK]), "Refunds within 30 days.", ["[1] ..."])
    assert v.status == "grounded" and v.ok and v.support_ratio == 1.0 and v.unsupported == []
    v = await verify(FakeLLM(verdicts=[OK + BAD]), "x", ["e"])
    assert v.status == "ungrounded" and not v.ok and v.unsupported == ["Refunds within 90 days."] and v.support_ratio == 0.5


async def test_verify_no_claims_is_grounded():  # a greeting / question has nothing to check
    v = await verify(FakeLLM(verdicts=[[]]), "How can I help?", ["e"])
    assert v.status == "grounded" and v.support_ratio is None


async def test_verify_retries_once_on_prose_then_succeeds():
    v = await verify(FakeLLM(verdicts=["looks fine", OK]), "x", ["e"])
    assert v.status == "grounded" and v.attempts == 2


async def test_verify_fails_closed_on_unparseable_twice():  # UT-GATE-07 / NEG-LLM-07
    v = await verify(FakeLLM(verdicts=["prose", "more prose"]), "x", ["e"])
    assert v.status == "ungrounded" and v.attempts == 2 and "fail closed" in v.error


async def test_verify_unavailable_is_unverified_not_blocking():
    v = await verify(FakeLLM(verdicts=[AllProvidersDown("down")]), "x", ["e"])
    assert v.status == "unverified" and v.ok and "unavailable" in v.error


async def test_verifier_prompt_contains_answer_and_evidence():
    llm = FakeLLM(verdicts=[OK])
    await verify(llm, "THE ANSWER", ["EVIDENCE ONE", "EVIDENCE TWO"])
    msgs = llm.verify_calls[0]
    assert "strict fact-checker" in msgs[0]["content"]
    assert "EVIDENCE ONE" in msgs[1]["content"] and "EVIDENCE TWO" in msgs[1]["content"] and "THE ANSWER" in msgs[1]["content"]


# ---------------- agent integration ----------------
async def test_grounded_answer_emits_grounding_with_score():
    llm = FakeLLM(say("Refunds within 30 days [1]."), verdicts=[OK])
    tc, ev = await go(deps(llm, verify_answers=True), Q)
    g = T(ev, "grounding")[0]
    assert g["status"] == "grounded" and 0.5 < g["score"] <= 1.0 and tc.result.outcome == "answered"
    assert ("verify", "done") in [(d["id"], d["status"]) for t, d in ev if t == "step"]
    assert not T(ev, "retract") and tc.result.text == "Refunds within 30 days [1]."


async def test_ungrounded_draft_is_retracted_regenerated_then_passes():
    llm = FakeLLM(say("Refunds within 90 days [1]."), say("Refunds within 30 days [1]."), verdicts=[BAD, OK])
    tc, ev = await go(deps(llm, verify_answers=True), Q)
    r = T(ev, "retract")[0]
    assert r["will_retry"] is True and r["unsupported"] == ["Refunds within 90 days."]
    assert tc.result.text == "Refunds within 30 days [1]." and tc.result.outcome == "answered"  # draft removed from the record
    assert [g["status"] for g in T(ev, "grounding")] == ["ungrounded", "grounded"]
    retry_prompt = llm.calls[1][-1]["content"]
    assert "not fully supported" in retry_prompt and "Refunds within 90 days." in retry_prompt


async def test_ungrounded_twice_escalates_low_confidence_and_keeps_no_draft():
    llm = FakeLLM(say("Refunds within 90 days [1]."), say("Refunds within 60 days [1]."), verdicts=[BAD, BAD])
    d = deps(llm, verify_answers=True)
    tc, ev = await go(d, Q)
    assert [r["will_retry"] for r in T(ev, "retract")] == [True, False]
    esc = T(ev, "escalated")[0]
    assert esc["reason"] == "low_confidence" and tc.result.outcome == "escalated"
    assert "90 days" not in tc.result.text and "60 days" not in tc.result.text and esc["ticket_id"] in tc.result.text
    assert d.tickets.rows[0]["reason"] == "low_confidence"


async def test_verifier_outage_keeps_answer_but_flags_unverified():
    llm = FakeLLM(say("Refunds within 30 days [1]."), verdicts=[AllProvidersDown("x")])
    tc, ev = await go(deps(llm, verify_answers=True), Q)
    g = T(ev, "grounding")[0]
    assert g["status"] == "unverified" and g["score"] is None and tc.result.outcome == "answered"
    assert "30 days" in tc.result.text and not T(ev, "retract")


async def test_no_verification_without_evidence_or_after_model_escalation():
    # no retrieved chunks and no tools -> nothing to verify against
    llm = FakeLLM(say("Hello! How can I help?"))
    tc, ev = await go(deps(llm, hits=[], verify_answers=True), "yes please")
    assert llm.verify_calls == [] and not T(ev, "grounding") and tc.result.outcome == "answered"
    # the model handed off to a human itself: the closing message is not fact-checked
    llm = FakeLLM(call("escalate_to_human", {"reason": "user_request"}), say("A teammate will reach out."))
    tc, ev = await go(deps(llm, verify_answers=True), "this is wrong, my account is broken somehow")
    assert llm.verify_calls == [] and tc.result.outcome == "escalated"


async def test_tool_results_count_as_evidence():
    llm = FakeLLM(call("get_subscription"), say("You are on the Pro plan with 10 seats."), verdicts=[OK])
    await go(deps(llm, verify_answers=True), "what plan am I on right now?", state={"verified_user_id": "U2", "tier": "pro"})
    evidence_msg = llm.verify_calls[0][1]["content"]
    assert "tool:get_subscription" in evidence_msg and '"seats": 10' in evidence_msg


async def test_verifier_cost_and_tokens_are_accounted_without_changing_answering_model():
    llm = FakeLLM(say("Refunds within 30 days [1].", model="mock-primary", i=100, o=20), verdicts=[OK])
    tc, _ = await go(deps(llm, verify_answers=True), Q)
    r = tc.result
    assert (r.tokens_in, r.tokens_out) == (150, 30) and r.model == "mock-primary"
    sp = next(s for s in tc.tracer.spans if s.name == "verify")
    assert sp.attrs["status"] == "grounded" and sp.attrs["verifier_model"] == "mock-fallback"


# ---------------- buffer mode (voice): never speak an unverified draft ----------------
async def test_buffer_mode_holds_draft_until_verified_then_flushes():
    llm = FakeLLM(say("Refunds within 30 days."), verdicts=[OK])
    tc, ev = await go(deps(llm, verify_answers=True), Q, buffer=True)
    names = [t for t, _ in ev]
    assert names.index("grounding") < names.index("token")  # nothing spoken before the check passed
    assert tc.result.text == "Refunds within 30 days."


async def test_buffer_mode_never_emits_the_bad_draft():
    llm = FakeLLM(say("Refunds within 90 days."), say("Refunds within 30 days."), verdicts=[BAD, OK])
    tc, ev = await go(deps(llm, verify_answers=True), Q, buffer=True)
    spoken = "".join(d["delta"] for t, d in ev if t == "token")
    assert "90" not in spoken and spoken == "Refunds within 30 days." and not T(ev, "retract")  # nothing to retract


async def test_buffer_mode_flushes_narration_before_tool_calls():
    llm = FakeLLM([{"type": "text", "delta": "One moment."}, *call("get_subscription")], say("You're on Pro."))
    tc, ev = await go(deps(llm), "what plan am I on right now?", state={"verified_user_id": "U2", "tier": "pro"}, buffer=True)
    toks = [d["delta"] for t, d in ev if t == "token"]
    assert toks[0] == "One moment." and tc.result.text == "One moment.\n\nYou're on Pro."
    names = [t for t, _ in ev]
    assert names.index("token") < names.index("tool_start")  # spoken while the tool runs


def test_grounding_event_is_valid_wire_event():
    from app.events import Event

    Event(seq=0, type="grounding", data={"status": "grounded"})
    Event(seq=1, type="retract", data={"reason": "x"})
    assert json.dumps(Event(seq=2, type="grounding", data={}).model_dump())

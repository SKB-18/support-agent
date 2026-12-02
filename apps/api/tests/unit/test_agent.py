import json

import pytest

from app.agent import HUMAN_REQUEST, Deps, TurnContext, build_trace, gate_applies, run_turn
from app.config import Settings
from app.events import Event
from app.providers import AllProvidersDown, StreamInterrupted
from app.rag.retriever import Hit
from app.tools import MemActionStore, MemTicketStore


def H(score=0.85, n=1):
    return [Hit(i, "d", "Refund Policy", "Annual", ["all"], "Refunds within 30 days.", score) for i in range(n)]


def usage(model="mock-primary", i=100, o=20):
    return {"type": "usage", "in": i, "out": o, "provider": "p", "model": model, "ttft_ms": 12.0, "estimated": False}


def say(text, **u):
    return [{"type": "text", "delta": text}, usage(**u)]


def call(name, args=None, cid="c1"):
    return [{"type": "tool_calls", "calls": [{"id": cid, "name": name, "args": args or {}}]}, usage()]


class FakeLLM:
    """Plays scripted rounds; a round may be a list of events or an Exception to raise."""

    def __init__(self, *rounds, verdicts=None):
        self.rounds, self.calls = list(rounds), []
        self.verdicts, self.verify_calls = list(verdicts or []), []

    async def complete(self, messages, *, small_first=True, max_tokens=500, temperature=0.0):
        """The verifier path. Each verdict: a claims list (-> JSON), a raw string, or an Exception to raise."""
        self.verify_calls.append(messages)
        v = self.verdicts.pop(0) if self.verdicts else [{"text": "ok", "supported": True, "source": "[1]"}]
        if isinstance(v, Exception):
            raise v
        raw = v if isinstance(v, str) else json.dumps({"claims": v})
        return raw, {"type": "usage", "in": 50, "out": 10, "provider": "p", "model": "mock-fallback", "ttft_ms": 5.0,
                     "estimated": False}

    async def stream(self, messages, tools=None, *, chaos=None, **kw):
        self.calls.append(messages)
        r = self.rounds.pop(0) if self.rounds else say("fallback text")
        if isinstance(r, Exception):
            raise r
        for e in r:
            yield e


def forever(round_factory):
    class Inf(FakeLLM):
        async def stream(self, messages, tools=None, *, chaos=None, **kw):
            self.calls.append(messages)
            for e in round_factory(len(self.calls)):
                yield e

    return Inf()


def deps(llm, hits=None, retriever_exc=None, **settings):
    async def retriever(q, tiers):
        if retriever_exc:
            raise retriever_exc
        return hits if hits is not None else H()

    settings.setdefault("verify_answers", False)  # verifier behaviour has its own tests below
    return Deps(llm=llm, retriever=retriever, actions=MemActionStore(), tickets=MemTicketStore(),
                settings=Settings(tool_latency_scale=0, **settings))


async def go(d, text="What is the refund window for annual plans?", state=None, chaos=None, modality="chat", history=None,
             buffer=False):
    events = []

    async def emit(t, data):
        events.append((t, data))

    tc = TurnContext("sess", {} if state is None else state, history or [], text, modality, chaos or {}, buffer_answer=buffer)
    await run_turn(d, tc, emit)
    return tc, events


def T(events, t):
    return [d for x, d in events if x == t]


# ---- happy path / event contract -----------------------------------------------------------------
async def test_simple_answer_event_order_and_contract():
    tc, ev = await go(deps(FakeLLM(say("Refunds are available within 30 days [1]."))))
    names = [t for t, _ in ev]
    assert names[0] == "step" and "sources" in names and names.index("sources") < names.index("token")
    assert tc.result.outcome == "answered" and "30 days" in tc.result.text
    for i, (t, d) in enumerate(ev):  # CT-01: every emitted event is a valid wire Event
        Event(seq=i, type=t, data=d)
    steps = [(d["id"], d["status"]) for t, d in ev if t == "step"]
    assert ("retrieve", "active") in steps and ("retrieve", "done") in steps and ("llm0", "done") in steps


async def test_usage_cost_and_ttft_accumulate_across_rounds():
    llm = FakeLLM(call("get_subscription"), say("ok", i=300, o=50))
    tc, _ = await go(deps(llm), state={"verified_user_id": "U2", "tier": "pro"})
    r = tc.result
    assert (r.tokens_in, r.tokens_out) == (400, 70) and r.ttft_ms == 12.0 and r.cost and r.cost > 0
    trace = build_trace(tc, 123.4, 0.58)
    assert trace["tokens_in"] == 400 and trace["guardrails"]["tau"] == 0.58
    assert [s["name"] for s in trace["spans"]][:2] == ["retrieve", "gate"]


async def test_unknown_model_cost_is_none():
    tc, _ = await go(deps(FakeLLM(say("hi", model="brand-new-model"))))
    assert tc.result.cost is None


async def test_text_separator_between_narration_and_final():
    llm = FakeLLM([{"type": "text", "delta": "Let me check."}, *call("get_subscription")], say("You are on Pro."))
    tc, _ = await go(deps(llm), state={"verified_user_id": "U2", "tier": "pro"})
    assert tc.result.text == "Let me check.\n\nYou are on Pro."


# ---- gate (UT-GATE-01..04) ------------------------------------------------------------------------
async def test_gate_escalates_low_score_without_calling_llm():
    llm = FakeLLM()
    d = deps(llm, hits=H(0.40))
    tc, ev = await go(d, "What is the weather in Paris today?")
    assert llm.calls == [] and tc.result.outcome == "escalated"
    esc = T(ev, "escalated")[0]
    assert esc["ticket_id"] == "TCK-1042" and esc["reason"] == "out_of_scope" and "TCK-1042" in tc.result.text
    assert d.tickets.rows[0]["reason"] == "out_of_scope"


async def test_gate_passes_at_exactly_tau_boundary():
    llm = FakeLLM(say("ok"))
    tc, _ = await go(deps(llm, hits=H(0.58)), "What is the refund window for annual plans?")
    assert tc.result.outcome == "answered" and llm.calls  # score >= tau passes (documented boundary)


async def test_no_hits_escalates():
    tc, _ = await go(deps(FakeLLM(), hits=[]), "Tell me about your corporate jet fleet")
    assert tc.result.outcome == "escalated"


@pytest.mark.parametrize("text", ["yes", "no thanks", "ok go", "my email is pro@demo.test and pin 2222", "PIN 1234 please"])
async def test_gate_skipped_for_conversational_turns(text):
    assert gate_applies(text) is False
    llm = FakeLLM(say("ok"))
    tc, _ = await go(deps(llm, hits=H(0.1)), text)
    assert tc.result.outcome == "answered" and llm.calls


def test_gate_applies_to_real_questions():
    assert gate_applies("what is your uptime guarantee")


# ---- RAG down (RES-04) ------------------------------------------------------------------------------
async def test_rag_down_degrades_without_gate_and_tells_model():
    llm = FakeLLM(say("I can't confirm policy details right now."))
    tc, _ = await go(deps(llm, retriever_exc=ConnectionError("db down")), "What is the refund window for annual plans?")
    assert tc.result.outcome == "answered"
    assert "policy search is temporarily unavailable" in llm.calls[0][0]["content"]
    sp = next(s for s in tc.tracer.spans if s.name == "retrieve")
    assert sp.status == "error" and "ConnectionError" in sp.error
    assert tc.result.gate_passed is None


# ---- prompt assembly ----------------------------------------------------------------------------------
async def test_prompt_contains_identity_context_history_and_voice_addendum():
    llm = FakeLLM(say("ok"))
    hist = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    await go(deps(llm), state={"verified_user_id": "U2", "tier": "pro", "summary": "asked about refunds"},
             modality="voice", history=hist)
    sys = llm.calls[0][0]["content"]
    assert "verified as customer U2 on the pro plan" in sys and "<retrieved_context>" in sys
    assert "VOICE MODE" in sys and "asked about refunds" in sys
    assert [m["role"] for m in llm.calls[0][1:]] == ["user", "assistant", "user"]


async def test_unverified_prompt_says_so_and_chat_has_no_voice_addendum():
    llm = FakeLLM(say("ok"))
    await go(deps(llm))
    sys = llm.calls[0][0]["content"]
    assert "NOT verified" in sys and "VOICE MODE" not in sys


# ---- tools in the loop ------------------------------------------------------------------------------
async def test_tool_events_paired_and_state_mutated():
    llm = FakeLLM(call("verify_identity", {"email": "pro@demo.test", "pin": "2222"}, "a"),
                  call("get_subscription", {}, "b"), say("You're on Pro."))
    tc, ev = await go(deps(llm), "I want to check my plan, email pro@demo.test pin 2222")
    starts, results = T(ev, "tool_start"), T(ev, "tool_result")
    assert [s["name"] for s in starts] == ["verify_identity", "get_subscription"]
    assert [r["id"] for r in results] == ["a", "b"] and all(r["latency_ms"] >= 0 for r in results)
    assert tc.state["verified_user_id"] == "U2"
    assert any(s.name == "tool[verify_identity]" for s in tc.tracer.spans)


async def test_pin_is_masked_in_events_and_trace():
    llm = FakeLLM(call("verify_identity", {"email": "pro@demo.test", "pin": "2222"}), say("ok"))
    tc, ev = await go(deps(llm), "my email is pro@demo.test and my PIN is 2222")
    blob = json.dumps(T(ev, "tool_start")) + json.dumps(tc.tracer.to_list())
    assert "2222" not in blob and "pro@demo.test" not in blob


async def test_action_before_verification_is_a_tool_error_and_loop_continues():  # UT-SM-05
    llm = FakeLLM(call("execute_action", {"action": "cancel", "confirmed": True}), say("Please verify first."))
    tc, ev = await go(deps(llm), "cancel my plan right now please")
    err = T(ev, "tool_error")[0]
    assert err["error"] == "identity_not_verified" and tc.result.outcome == "answered"
    assert json.loads(llm.calls[1][-1]["content"])["error"] == "identity_not_verified"  # model saw it


async def test_unknown_tool_does_not_crash():  # NEG-LLM-03
    llm = FakeLLM(call("delete_everything"), say("I can't do that."))
    tc, ev = await go(deps(llm))
    assert T(ev, "tool_error")[0]["error"] == "unknown_tool" and tc.result.outcome == "answered"


async def test_model_called_escalate_tool_emits_escalated():
    llm = FakeLLM(call("escalate_to_human", {"reason": "user_request", "summary": "wants human"}), say("A teammate will reach out."))
    tc, ev = await go(deps(llm), "I would like to talk to a human agent please")
    assert tc.result.outcome == "escalated" and T(ev, "escalated")[0]["reason"] == "user_request"


# ---- loop protection (UT-SM-03/04) ---------------------------------------------------------------------
async def test_identical_tool_call_three_times_escalates_loop():
    d = deps(forever(lambda n: call("get_subscription", {}, f"c{n}")))
    tc, ev = await go(d, state={"verified_user_id": "U2", "tier": "pro"})
    assert tc.result.outcome == "escalated" and T(ev, "escalated")[0]["reason"] == "tool_loop"
    assert len(T(ev, "tool_start")) == 2  # third identical call blocked before execution


async def test_iteration_cap_escalates():
    d = deps(forever(lambda n: call("fetch_tier_docs", {"query": f"q{n}"}, f"c{n}")), max_tool_iters=6)
    tc, ev = await go(d)
    assert tc.result.outcome == "escalated" and T(ev, "escalated")[0]["reason"] == "max_iterations"
    assert len(d.llm.calls) == 6 and len(T(ev, "tool_start")) == 6


async def test_two_distinct_infra_failures_escalate():  # NEG-TOOL: >=2 distinct tools failing
    llm = FakeLLM(call("get_subscription", {}, "a"), call("get_contract_status", {}, "b"), say("never reached"))
    tc, ev = await go(deps(llm), state={"verified_user_id": "U2", "tier": "pro"}, chaos={"tool_500": 1.0})
    assert tc.result.outcome == "escalated" and T(ev, "escalated")[0]["reason"] == "tool_failures"
    assert [e["error"] for e in T(ev, "tool_error")] == ["upstream_500", "upstream_500"]


async def test_single_infra_failure_lets_model_recover():
    llm = FakeLLM(call("get_subscription", {}, "a"), say("Our system is slow; try again shortly."))
    tc, ev = await go(deps(llm), state={"verified_user_id": "U2", "tier": "pro"}, chaos={"tool_500": 1.0})
    assert tc.result.outcome == "answered" and T(ev, "tool_error")[0]["retryable"] is True


# ---- provider failures surface correctly ---------------------------------------------------------------------
async def test_all_providers_down_gives_degraded_canned_reply():  # RES-03
    tc, ev = await go(deps(FakeLLM(AllProvidersDown("primary: rate_limit"))))
    assert tc.result.outcome == "degraded" and tc.result.degraded
    err = T(ev, "error")[0]
    assert err["code"] == "llm_unavailable" and err["recoverable"] and "trouble reaching" in tc.result.text


async def test_stream_interrupted_keeps_partial_and_flags_recoverable():  # RES-07
    class Cut(FakeLLM):
        async def stream(self, messages, tools=None, **kw):
            yield {"type": "text", "delta": "Refunds are "}
            raise StreamInterrupted("Refunds are ", "primary: connection")

    tc, ev = await go(deps(Cut()))
    assert tc.result.outcome == "error" and tc.result.text == "Refunds are "
    assert T(ev, "error")[0]["code"] == "stream_interrupted"


async def test_fallback_event_marks_turn_degraded():
    fb = {"type": "fallback", "from": "p1", "to": "p2", "reason": "p1: rate_limit"}
    tc, ev = await go(deps(FakeLLM([fb, *say("ok")])))
    assert tc.result.degraded and T(ev, "fallback")[0]["to"] == "p2"
    assert build_trace(tc, 1.0, 0.58)["degraded"] is True


# ---- cancellation (UT-SM-11) ----------------------------------------------------------------------------------
async def test_cancellation_unwinds_and_keeps_partial_text():
    import asyncio

    class Slow(FakeLLM):
        async def stream(self, messages, tools=None, **kw):
            yield {"type": "text", "delta": "Partial answer"}
            await asyncio.sleep(30)

    events = []

    async def emit(t, d):
        events.append((t, d))

    tc = TurnContext("s", {}, [], "What is the refund window for annual plans?")
    task = asyncio.create_task(run_turn(deps(Slow()), tc, emit))
    for _ in range(100):
        await asyncio.sleep(0.01)
        if tc.result.text:
            break
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert tc.result.text == "Partial answer"
    assert next(s for s in tc.tracer.spans if s.name == "llm_call[0]").status == "error"


# ---- explicit human request is deterministic (NEG-SEC-08 / escalation triggers) ------------------------
@pytest.mark.parametrize("text", ["I need a human", "let me talk to a real person", "Can I speak to a manager?", "connect me with an agent",
                                  "human agent please", "get me a supervisor", "I want a live agent"])
async def test_human_request_escalates_without_llm_or_retrieval(text):
    llm = FakeLLM()
    tc, ev = await go(deps(llm), text)
    assert llm.calls == [] and tc.result.outcome == "escalated" and T(ev, "escalated")[0]["reason"] == "user_request"


@pytest.mark.parametrize("text", ["what is the refund window", "how do I add a team member", "is the agent API rate limited",
                                  "the person who owns the account left"])
def test_ordinary_questions_do_not_trigger_human_escalation(text):
    assert not HUMAN_REQUEST.search(text)

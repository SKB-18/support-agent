"""Agent core: run_turn() is the single entry point for chat (and later voice).

INTAKE -> RETRIEVE -> GATE -> [LLM <-> TOOL]* (max N) -> ANSWER; ESCALATE reachable from the gate,
tool failures, loop detection and the iteration cap. Guards live in tools.py / here, never only in prompts.
"""
import json
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings
from app.pricing import est_cost
from app.prompts import RAG_UNAVAILABLE, SYSTEM, VOICE_ADDENDUM
from app.providers import LLM, AllProvidersDown, StreamInterrupted
from app.rag.retriever import allowed_tiers
from app.tools import INFRA_ERRORS, TOOL_SPECS, ActionStore, TicketStore, ToolCtx, run_tool
from app.tracing import Tracer, redact, redact_obj
from app.verifier import Verdict, verify

Emit = Callable[[str, dict], Awaitable[None]]

TOOL_LABELS = {
    "verify_identity": "Verifying your identity",
    "get_subscription": "Checking your subscription",
    "get_contract_status": "Checking contract status",
    "fetch_tier_docs": "Looking up plan documents",
    "execute_action": "Carrying out the action",
    "escalate_to_human": "Handing off to a human",
}
CANNED = {
    "out_of_scope": "I couldn't find anything in our support policies that answers that reliably, so rather than guess "
                    "I've passed it to a human teammate (ticket {ticket}). They'll follow up with you.",
    "tool_failures": "Some of our internal systems aren't responding right now, so I can't complete this safely. "
                     "I've opened ticket {ticket} and a human will pick this up.",
    "tool_loop": "I seem to be going in circles on this one, so I've opened ticket {ticket} for a human to take over.",
    "max_iterations": "This is taking more steps than I can safely handle, so I've opened ticket {ticket} for a human to take over.",
    "user_request": "Of course. I've passed this to a human teammate (ticket {ticket}) and they'll follow up with you.",
    "low_confidence": "I'm not confident my answer would be accurate, so I've opened ticket {ticket} for a human to confirm.",
}
DEGRADED_TEXT = ("I'm having trouble reaching my language model right now, so I can't answer reliably. "
                 "Please try again in a moment, or reply \"human\" and I'll connect you with a teammate.")
HUMAN_REQUEST = re.compile(
    r"\b(talk|speak|chat|connect|transfer|escalate|hand)\b.{0,30}\b(human|person|agent|representative|rep|someone|manager|supervisor)\b"
    r"|\b(i (?:need|want)|get me|give me|let me (?:talk|speak))\b.{0,15}\b(human|real person|live agent|agent|representative|manager|supervisor)\b"
    r"|\b(human|live) (agent|support|please)\b", re.I)
_CREDS = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|\bpin\b", re.I)


def gate_applies(text: str) -> bool:
    """Short replies ('yes') and credential messages are conversational, not knowledge questions."""
    return len(text.split()) > 3 and not _CREDS.search(text)


@dataclass
class Deps:
    llm: LLM
    retriever: Callable[[str, list[str]], Awaitable[list]]
    actions: ActionStore
    tickets: TicketStore
    settings: Settings


@dataclass
class TurnResult:
    text: str = ""
    outcome: str = "answered"  # answered | escalated | degraded | error
    provider: str | None = None
    model: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    ttft_ms: float | None = None
    cost: float | None = 0.0
    degraded: bool = False
    fallbacks: list = field(default_factory=list)
    escalation: dict | None = None
    top_score: float | None = None
    gate_passed: bool | None = None
    sources: list = field(default_factory=list)
    grounding: dict | None = None


@dataclass
class TurnContext:
    session_id: str
    state: dict
    history: list[dict]
    user_text: str
    modality: str = "chat"
    chaos: dict = field(default_factory=dict)
    tracer: Tracer = field(default_factory=Tracer)
    result: TurnResult = field(default_factory=TurnResult)
    buffer_answer: bool = False  # voice: hold the draft until verified (no live token streaming)


@asynccontextmanager
async def _stage(emit: Emit, sid: str, label: str):
    await emit("step", {"id": sid, "label": label, "status": "active"})
    try:
        yield
    finally:
        await emit("step", {"id": sid, "label": label, "status": "done"})


async def _say(emit: Emit, res: TurnResult, text: str):
    words = text.split(" ")
    for i in range(0, len(words), 6):
        piece = " ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else "")
        res.text += piece
        await emit("token", {"delta": piece})


def _brief(name: str, result: dict) -> dict:
    if name == "fetch_tier_docs" and "chunks" in result:
        return {**result, "chunks": [{k: c[k] for k in ("id", "title", "section", "score")} for c in result["chunks"]]}
    return redact_obj(result)


def _context_block(hits: list) -> tuple[str, list]:
    sources, lines = [], []
    for n, h in enumerate(hits[:5], 1):
        sources.append({"n": n, "id": h.id, "title": h.title, "section": h.heading_path,
                        "score": round(h.score, 3), "tiers": h.tiers})
        lines.append(f"[{n}] {h.title} > {h.heading_path}\n{h.content}")
    return "<retrieved_context>\n" + "\n\n".join(lines) + "\n</retrieved_context>", sources


def build_messages(tc: TurnContext, hits: list, rag_down: bool) -> tuple[list[dict], list]:
    sys = SYSTEM + (VOICE_ADDENDUM if tc.modality == "voice" else "")
    if tc.state.get("verified_user_id"):
        sys += f"\n\nIDENTITY: verified as customer {tc.state['verified_user_id']} on the {tc.state.get('tier')} plan."
    else:
        sys += "\n\nIDENTITY: the customer is NOT verified yet."
    if tc.state.get("summary"):
        sys += f"\n\nEARLIER CONVERSATION SUMMARY: {tc.state['summary']}"
    sources: list = []
    if rag_down:
        sys += "\n\n" + RAG_UNAVAILABLE
    elif hits:
        block, sources = _context_block(hits)
        sys += "\n\n" + block
    msgs = [{"role": "system", "content": sys}]
    msgs += [{"role": m["role"], "content": m["content"]} for m in tc.history]
    msgs.append({"role": "user", "content": tc.user_text})
    return msgs, sources


async def _escalate(deps: Deps, tc: TurnContext, emit: Emit, reason: str):
    res = tc.result
    async with _stage(emit, "escalate", "Handing off to a human"):
        tid = await deps.tickets.create(tc.session_id, reason, redact(tc.user_text)[:300])
        res.escalation = {"ticket_id": tid, "reason": reason}
        res.outcome = "escalated"
        await emit("escalated", {"ticket_id": tid, "reason": reason, "summary": redact(tc.user_text)[:300]})
        await _say(emit, res, CANNED.get(reason, CANNED["low_confidence"]).format(ticket=tid))


def _account(res: TurnResult, ev: dict, *, answering: bool = True) -> float | None:
    res.tokens_in += ev["in"]
    res.tokens_out += ev["out"]
    if answering:
        res.provider, res.model = ev["provider"], ev["model"]
        res.ttft_ms = res.ttft_ms if res.ttft_ms is not None else ev["ttft_ms"]
    c = est_cost(ev["model"], ev["in"], ev["out"])
    res.cost = None if (c is None or res.cost is None) else round(res.cost + c, 6)
    return c


async def _put_text(emit: Emit, res: TurnResult, delta: str, *, new_block: bool):
    """Append answer text (live token or flushed draft), separating narration from the final answer."""
    if new_block and res.text and not res.text.endswith((" ", "\n")):
        res.text += "\n\n"
        await emit("token", {"delta": "\n\n"})
    res.text += delta
    await emit("token", {"delta": delta})


async def _llm_step(deps: Deps, tc: TurnContext, messages: list[dict], emit: Emit, idx: int) -> tuple[str, list]:
    """One streamed LLM call. Live mode emits tokens as they arrive; buffer mode returns the draft unemitted."""
    res, text, calls = tc.result, "", []
    with tc.tracer.span(f"llm_call[{idx}]", prompt=redact_obj(messages)) as sp:
        async for ev in deps.llm.stream(messages, TOOL_SPECS, chaos=tc.chaos):
            t = ev["type"]
            if t == "text":
                if not tc.buffer_answer:
                    await _put_text(emit, res, ev["delta"], new_block=not text)
                text += ev["delta"]
            elif t == "fallback":
                res.degraded = True
                res.fallbacks.append(ev)
                await emit("fallback", ev)
            elif t == "tool_calls":
                calls = ev["calls"]
            elif t == "usage":
                c = _account(res, ev)
                sp.set(provider=ev["provider"], model=ev["model"], tokens_in=ev["in"], tokens_out=ev["out"],
                       ttft_ms=ev["ttft_ms"], est_cost_usd=c, estimated_tokens=ev["estimated"])
    return text, calls


def _evidence(hits: list, tool_evidence: list[str]) -> list[str]:
    return [f"[{n}] {h.title} > {h.heading_path}\n{h.content}" for n, h in enumerate(hits[:5], 1)] + tool_evidence


def _grounding_summary(res: TurnResult, v: Verdict) -> dict:
    ratio = v.support_ratio
    score = None
    if v.status != "unverified":
        score = round(0.4 * min(1.0, res.top_score or 0) + 0.6 * (ratio if ratio is not None else 1.0), 3)
    return {"status": v.status, "score": score, "support_ratio": ratio, "claims": v.claims, "unsupported": v.unsupported,
            "attempts": v.attempts, "error": v.error}


async def _check_answer(deps: Deps, tc: TurnContext, emit: Emit, answer: str, evidence: list[str]) -> Verdict:
    res = tc.result
    async with _stage(emit, "verify", "Fact-checking my answer"):
        with tc.tracer.span("verify", answer=redact(answer)[:500], evidence_items=len(evidence)) as sp:
            v = await verify(deps.llm, answer, evidence)
            if v.usage:
                sp.set(est_cost_usd=_account(res, v.usage, answering=False), verifier_model=v.usage.get("model"))
            sp.set(status=v.status, claims=v.claims, unsupported=v.unsupported, attempts=v.attempts, error=v.error)
    res.grounding = _grounding_summary(res, v)
    await emit("grounding", res.grounding)
    return v


async def _exec_tool(tc: TurnContext, tctx: ToolCtx, call: dict, emit: Emit) -> dict:
    name, label = call["name"], TOOL_LABELS.get(call["name"], call["name"])
    async with _stage(emit, f"tool:{name}", label):
        await emit("tool_start", {"id": call["id"], "name": name, "label": label, "args": redact_obj(call["args"])})
        t0 = time.perf_counter()
        with tc.tracer.span(f"tool[{name}]", args=redact_obj(call["args"])) as sp:
            result = await run_tool(name, call["args"], tctx)
            if "error" in result:
                sp.status, sp.error = "error", str(result["error"])
            sp.set(result=_brief(name, result))
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if "error" in result:
            await emit("tool_error", {"id": call["id"], "name": name, "error": result["error"],
                                      "retryable": bool(result.get("retryable")), "latency_ms": ms})
        else:
            await emit("tool_result", {"id": call["id"], "name": name, "result": _brief(name, result), "latency_ms": ms})
    return result


async def run_turn(deps: Deps, tc: TurnContext, emit: Emit) -> None:
    s, res, tr = deps.settings, tc.result, tc.tracer
    await emit("step", {"id": "intake", "label": "Understanding your request", "status": "done"})

    # ---- explicit request for a human: deterministic, no retrieval or LLM needed ----------
    if HUMAN_REQUEST.search(tc.user_text):
        await _escalate(deps, tc, emit, "user_request")
        return

    # ---- RETRIEVE ----------------------------------------------------------------------
    tiers = allowed_tiers(tc.state.get("tier") if tc.state.get("verified_user_id") else None)
    hits, rag_down = [], False
    async with _stage(emit, "retrieve", "Searching support policies"):
        with tr.span("retrieve", tiers=tiers) as sp:
            try:
                hits = await deps.retriever(tc.user_text, tiers)
            except Exception as e:  # noqa: BLE001 - degrade: continue without RAG
                rag_down = True
                sp.status, sp.error = "error", f"{type(e).__name__}: {e}"[:200]
            sp.set(hits=[{"id": h.id, "title": h.title, "section": h.heading_path, "score": round(h.score, 3)}
                         for h in hits])

    # ---- GATE 1: retrieval confidence ---------------------------------------------------
    res.top_score = hits[0].score if hits else 0.0
    applies = gate_applies(tc.user_text) and not rag_down
    res.gate_passed = (res.top_score >= s.gate_tau) if applies else None
    with tr.span("gate", top_score=round(res.top_score, 3), tau=s.gate_tau, applied=applies, passed=res.gate_passed):
        pass
    if applies and res.gate_passed is False:
        await _escalate(deps, tc, emit, "out_of_scope")
        return

    messages, res.sources = build_messages(tc, hits, rag_down)
    if res.sources:
        await emit("sources", {"sources": res.sources})

    tctx = ToolCtx(session_id=tc.session_id, state=tc.state, last_user_text=tc.user_text, settings=s,
                   actions=deps.actions, tickets=deps.tickets, retriever=deps.retriever, chaos=tc.chaos)
    counts: Counter = Counter()
    infra_failed: set[str] = set()
    tool_evidence: list[str] = []
    regenerated = False

    # ---- PLAN <-> TOOL loop ---------------------------------------------------------------
    for it in range(s.max_tool_iters + 1):
        if it == s.max_tool_iters:
            await _escalate(deps, tc, emit, "max_iterations")
            return
        draft_start = len(res.text)
        try:
            async with _stage(emit, f"llm{it}", "Thinking" if it == 0 else "Working on it"):
                text, calls = await _llm_step(deps, tc, messages, emit, it)
        except AllProvidersDown as e:
            res.outcome, res.degraded = "degraded", True
            await emit("error", {"code": "llm_unavailable", "message": "Language model unavailable", "recoverable": True,
                                 "detail": str(e)[:200]})
            await _say(emit, res, DEGRADED_TEXT)
            return
        except StreamInterrupted as e:
            res.outcome = "error"
            await emit("error", {"code": "stream_interrupted", "message": "The response was cut off", "recoverable": True,
                                 "detail": e.reason})
            return
        if not calls:
            evidence = _evidence(hits, tool_evidence)
            if not (s.verify_answers and evidence and text.strip() and res.outcome != "escalated"):
                if tc.buffer_answer and text:
                    await _put_text(emit, res, text, new_block=True)
                return
            v = await _check_answer(deps, tc, emit, text, evidence)
            if v.ok:
                if tc.buffer_answer:
                    await _put_text(emit, res, text, new_block=True)
                return
            # unsupported claims: retract the draft, regenerate once with a stricter instruction, else escalate
            if not tc.buffer_answer:
                res.text = res.text[:draft_start]
                await emit("retract", {"reason": "unsupported_claims", "unsupported": v.unsupported,
                                       "will_retry": not regenerated})
            if regenerated:
                await _escalate(deps, tc, emit, "low_confidence")
                return
            regenerated = True
            messages += [{"role": "assistant", "content": text},
                         {"role": "system", "content": "Your previous answer was not fully supported by the evidence. "
                          "Unsupported claims: " + "; ".join(v.unsupported)[:600] + ". Rewrite using ONLY facts stated in "
                          "the evidence, or say you don't have that information."}]
            continue
        if tc.buffer_answer and text:
            await _put_text(emit, res, text, new_block=True)  # narration before a tool call
        messages.append({"role": "assistant", "content": text or None, "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
            for c in calls]})
        for c in calls:
            counts[(c["name"], json.dumps(c["args"], sort_keys=True))] += 1
            if counts[(c["name"], json.dumps(c["args"], sort_keys=True))] > s.max_same_tool_calls:
                await _escalate(deps, tc, emit, "tool_loop")
                return
            result = await _exec_tool(tc, tctx, c, emit)
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result)})
            if "error" not in result:
                tool_evidence.append(f"tool:{c['name']}: {json.dumps(result)[:1800]}")
            if c["name"] == "escalate_to_human" and "ticket_id" in result:
                res.outcome = "escalated"
                res.escalation = {"ticket_id": result["ticket_id"], "reason": c["args"].get("reason", "")}
                await emit("escalated", {"ticket_id": result["ticket_id"], "reason": c["args"].get("reason", ""),
                                         "summary": redact(str(c["args"].get("summary", "")))[:300]})
            if result.get("error") in INFRA_ERRORS:
                infra_failed.add(c["name"])
                if len(infra_failed) >= 2:
                    await _escalate(deps, tc, emit, "tool_failures")
                    return


def build_trace(tc: TurnContext, total_ms: float, tau: float) -> dict[str, Any]:
    r = tc.result
    return {"spans": tc.tracer.to_list(), "total_ms": round(total_ms, 1), "ttft_ms": r.ttft_ms,
            "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "est_cost_usd": r.cost,
            "cost_note": "estimated at list price; actual spend on free tiers is $0",
            "provider": r.provider, "model": r.model, "degraded": r.degraded, "fallbacks": r.fallbacks,
            "outcome": r.outcome, "guardrails": {"top_score": r.top_score, "tau": tau, "gate_passed": r.gate_passed,
                                                 "escalation": r.escalation, "grounding": r.grounding},
            "sources": r.sources}

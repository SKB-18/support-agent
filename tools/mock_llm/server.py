"""Mock OpenAI-compatible LLM (streaming + tool calls) with scripted scenarios and failure injection.

Run:  uvicorn tools.mock_llm.server:app --port 9000        (from the repo root)

Scenario selection is by conversation content (a cancel flow, an FAQ), plus magic tags in the last user
message for tests:  [[fail:429]] [[fail:429:2]] [[fail:503]] [[fail:hang]] [[fail:midstream]]
[[fail:garbage]] [[fail:empty]] [[scenario:loop]] [[scenario:badtool]] [[scenario:slow]] [[scenario:pin]]
Failure tags only hit model "mock-primary" so the fallback ladder is deterministic.
Global chaos for load tests:  POST /_control {"mode":"429","rate":0.3,"latency_ms":0,"token_delay_ms":0}
"""
import asyncio
import hashlib
import json
import random
import re
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="mock-llm")
CONTROL: dict = {"mode": None, "rate": 1.0, "latency_ms": 0, "token_delay_ms": 0, "verifier": None}
# verifier: None | "garbage" (prose, not JSON) | "down" (503 for verifier calls only)
_attempts: dict[str, int] = {}

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PIN = re.compile(r"(?:pin\D{0,12})(\d{4})|\b(\d{4})\b", re.I)
AFFIRM = re.compile(r"^\s*(yes|yep|yeah|y|confirm|sure|ok|okay|go ahead|proceed|do it)\b", re.I)


def _text(m: dict) -> str:
    c = m.get("content")
    return c if isinstance(c, str) else ""


def _tool_calls(*calls: tuple[str, dict]) -> dict:
    return {"kind": "tools", "calls": calls}


NUM = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?")


def _numbers(text: str) -> set[str]:
    return {n.strip("$%").replace(",", "") for n in NUM.findall(text)}


def verifier_reply(messages: list[dict]) -> dict:
    """Plays the fact-checker: a claim is 'supported' iff every number in it appears in the evidence."""
    content = _text(messages[-1])
    ev, _, ans = content.partition("\n\nANSWER:\n")
    evidence_nums = _numbers(ev)
    claims = []
    for sent in [x for x in re.split(r"(?<=[.!?])\s+", ans.strip()) if x.strip()]:
        nums = {n for n in _numbers(re.sub(r"\[\d+\]", "", sent)) if n not in {"1", "2", "3", "4", "5"} or len(n) > 1}
        if not nums:
            continue
        claims.append({"text": sent[:200], "supported": nums <= evidence_nums, "source": "[1]" if nums <= evidence_nums else None})
    if CONTROL.get("verifier") == "garbage":
        return {"kind": "text", "text": "Sure! The answer looks mostly fine to me."}
    return {"kind": "text", "text": json.dumps({"claims": claims})}


def decide(messages: list[dict]) -> dict:
    if messages and "strict fact-checker" in _text(messages[0]):
        return verifier_reply(messages)
    if messages and "Summarize the conversation" in _text(messages[0]):
        convo = _text(messages[-1])
        return {"kind": "text", "text": "Summary: " + re.sub(r"\s+", " ", convo)[:160]}
    users = [m for m in messages if m["role"] == "user"]
    last_user = _text(users[-1]) if users else ""
    after_user = messages[max(i for i, m in enumerate(messages) if m["role"] == "user") + 1:] if users else []
    tool_msgs = [m for m in after_user if m["role"] == "tool"]
    n = len(tool_msgs)
    all_user = " ".join(_text(m) for m in users)
    system = _text(messages[0]) if messages and messages[0]["role"] == "system" else ""
    ctx = re.search(r"<retrieved_context>\n(.*?)\n</retrieved_context>", system, re.S)

    last_tool = json.loads(tool_msgs[-1]["content"]) if tool_msgs else {}
    if isinstance(last_tool, dict) and last_tool.get("error") and n:
        err = last_tool["error"]
        return {"kind": "text", "text": f"I couldn't complete that step: {err}. {last_tool.get('hint', '')}".strip()}

    retry_hint = any("not fully supported" in _text(m) for m in messages if m["role"] == "system")
    if "[[scenario:hallucinate]]" in last_user or "[[scenario:stubborn]]" in last_user:
        stubborn = "[[scenario:stubborn]]" in last_user
        if ctx and (retry_hint and not stubborn):
            body = ctx.group(1).split("\n", 1)[-1]
            first = re.split(r"(?<=[.!?])\s", body.strip())[0]
            return {"kind": "text", "text": f"According to our policy: {first} [1]"}
        return {"kind": "text", "text": "Refunds are available within 90 days of purchase, no questions asked. [1]"}

    if "[[scenario:loop]]" in last_user:
        return _tool_calls(("get_subscription", {}))
    if "[[scenario:badtool]]" in last_user:
        return _tool_calls(("delete_everything", {})) if n == 0 else {"kind": "text", "text": "I can't do that."}
    if "[[scenario:slow]]" in last_user:
        return {"kind": "text", "text": " ".join(f"word{i}" for i in range(60)), "slow": True}
    if "[[scenario:pin]]" in last_user:
        em = EMAIL.search(all_user)
        pins = [a or b for a, b in PIN.findall(last_user)]
        return _tool_calls(("verify_identity", {"email": em.group(0) if em else "x@y.z", "pin": pins[0] if pins else "0000"})) \
            if n == 0 else {"kind": "text", "text": "Verification attempt processed."}
    if "[[scenario:escalate]]" in last_user:
        return _tool_calls(("escalate_to_human", {"reason": "user_request", "summary": "customer asked for a human"})) \
            if n == 0 else {"kind": "text", "text": "I've asked a teammate to follow up."}
    if "[[scenario:docs]]" in last_user:
        return _tool_calls(("fetch_tier_docs", {"query": re.sub(r"\[\[.*?\]\]", "", last_user).strip()})) \
            if n == 0 else {"kind": "text", "text": "Here is what the plan docs say."}

    intent_cancel = re.search(r"\b(cancel|refund)\b", all_user, re.I)
    asked_confirm = any("go ahead" in _text(m).lower() or "(yes/no)" in _text(m).lower()
                        for m in messages if m["role"] == "assistant")
    if intent_cancel and AFFIRM.match(last_user) and asked_confirm:
        if n == 0:
            action = "refund_request" if re.search(r"refund", all_user, re.I) else "cancel"
            return _tool_calls(("execute_action", {"action": action, "confirmed": True}))
        res = json.loads(tool_msgs[-1]["content"])
        extra = f" Refund: ${res['amount_usd']}." if "amount_usd" in res else ""
        dup = " (this was already processed earlier)" if res.get("already_done") else ""
        return {"kind": "text", "text": f"Done. Your request is complete{dup}. Confirmation {res.get('confirmation_id')}.{extra}"}
    if intent_cancel:
        em, pins = EMAIL.search(all_user), [a or b for a, b in PIN.findall(all_user)]
        if "I'm verified" in system or "verified as customer" in system:
            verified = True
        else:
            verified = False
        if not verified and n == 0:
            if em and pins:
                return _tool_calls(("verify_identity", {"email": em.group(0), "pin": pins[-1]}))
            return {"kind": "text", "text": "I can help with that. Please share your account email and 4-digit support PIN so I can verify you."}
        seq = ["verify_identity", "get_subscription", "get_contract_status", "fetch_tier_docs"] if not verified \
            else ["get_subscription", "get_contract_status", "fetch_tier_docs"]
        if n < len(seq):
            name = seq[n]
            if name == "verify_identity":
                return _tool_calls((name, {"email": em.group(0) if em else "", "pin": pins[-1] if pins else ""}))
            if name == "fetch_tier_docs":
                return _tool_calls((name, {"query": "cancellation and refund policy"}))
            return _tool_calls((name, {}))
        return {"kind": "text", "text": "I've checked your plan, contract and our policy [1]. Shall I go ahead and process this? Please reply yes to confirm."}

    if ctx:
        first = ctx.group(1).split("\n", 1)
        body = first[1] if len(first) > 1 else first[0]
        sentence = re.split(r"(?<=[.!?])\s", body.strip())[0]
        return {"kind": "text", "text": f"According to our policy: {sentence} [1]"}
    return {"kind": "text", "text": "I don't have that information."}


def _chunk(model: str, delta: dict, finish=None, usage=None) -> str:
    obj = {"id": "chatcmpl-mock", "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
           "choices": [{"index": 0, "delta": delta, "finish_reason": finish}] if usage is None else []}
    if usage:
        obj["usage"] = usage
    return f"data: {json.dumps(obj)}\n\n"


def _err(status: int, msg: str, headers: dict | None = None):
    return JSONResponse({"error": {"message": msg, "type": "mock_error"}}, status_code=status, headers=headers or {})


@app.post("/_control")
async def control(request: Request):
    CONTROL.update(await request.json())
    _attempts.clear()
    return CONTROL


@app.get("/_control")
async def get_control():
    return CONTROL


@app.post("/v1/chat/completions")
async def completions(request: Request):
    body = await request.json()
    model, messages = body.get("model", "mock-primary"), body["messages"]
    users = [m for m in messages if m["role"] == "user"]
    last_user = _text(users[-1]) if users else ""
    key = hashlib.md5((model + last_user + str(len(messages))).encode()).hexdigest()
    _attempts[key] = _attempts.get(key, 0) + 1

    if CONTROL["latency_ms"]:
        await asyncio.sleep(CONTROL["latency_ms"] / 1000)
    mode = CONTROL["mode"] if (CONTROL["mode"] and random.random() < CONTROL["rate"]) else None
    tag = re.search(r"\[\[fail:(\w+)(?::(\d+))?\]\]", last_user) if model == "mock-primary" else None
    if tag:
        limit = int(tag.group(2) or 10_000)
        mode = tag.group(1) if _attempts[key] <= limit else None

    is_verifier = bool(messages) and "strict fact-checker" in _text(messages[0])
    if is_verifier and CONTROL.get("verifier") == "down":
        return _err(503, "verifier down (simulated)")
    if mode == "429":
        return _err(429, "Rate limit reached for mock (simulated)", {"retry-after": "0"})
    if mode == "429daily":
        return _err(429, "Rate limit reached: tokens per day (TPD) exceeded (simulated)", {"retry-after": "3600"})
    if mode == "503":
        return _err(503, "mock upstream unavailable")
    if mode == "400tool":
        return _err(400, "tool_use_failed: malformed tool call (simulated)")
    if mode == "hang":
        await asyncio.sleep(120)

    plan = decide(messages)
    prompt_tokens = len(json.dumps(messages)) // 4
    delay = (CONTROL["token_delay_ms"] or (40 if plan.get("slow") else 0)) / 1000

    async def gen():
        if plan["kind"] == "text":
            if mode == "empty":
                yield _chunk(model, {"role": "assistant", "content": ""})
            else:
                words = plan["text"].split(" ")
                for i, w in enumerate(words):
                    yield _chunk(model, {"role": "assistant", "content": w + (" " if i < len(words) - 1 else "")})
                    if delay:
                        await asyncio.sleep(delay)
                    if mode == "midstream" and i == min(3, len(words) - 1):
                        raise RuntimeError("simulated mid-stream disconnect")
            yield _chunk(model, {}, finish="stop")
            out_tokens = int(len(plan["text"].split()) * 1.3) + 1
        else:
            for idx, (name, args) in enumerate(plan["calls"]):
                a = "{not valid json" if mode == "garbage" else json.dumps(args)
                yield _chunk(model, {"tool_calls": [{"index": idx, "id": f"call_{idx}_{int(time.time()*1000)%100000}",
                                                     "type": "function", "function": {"name": name, "arguments": a}}]})
            yield _chunk(model, {}, finish="tool_calls")
            out_tokens = 20
        yield _chunk(model, {}, usage={"prompt_tokens": prompt_tokens, "completion_tokens": out_tokens,
                                       "total_tokens": prompt_tokens + out_tokens})
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.post("/v1/audio/transcriptions")
async def transcriptions(request: Request):
    """Mock Whisper: the 'audio' is the utterance as UTF-8 text (deterministic tests)."""
    if CONTROL.get("stt") == "down":
        return _err(503, "stt down")
    raw = await request.body()
    m = re.search(rb'filename="[^"]*"\r\nContent-Type: [^\r]*\r\n\r\n(.*?)\r\n--', raw, re.S)
    return {"text": (m.group(1).decode("utf-8", "ignore") if m else "").strip()}

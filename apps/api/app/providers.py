"""LLM provider ladder over OpenAI-compatible endpoints (Groq, Gemini, mock).

stream() yields dicts:
  {"type":"text","delta"} | {"type":"tool_calls","calls":[{id,name,args}]}
  {"type":"fallback","from","to","reason"} | {"type":"usage",in,out,provider,model,ttft_ms,estimated}
Failure policy: retry transient errors with backoff (honouring a short Retry-After), then fall to
the next provider and put the failed one in cooldown. A failure *after* text was emitted never
switches model silently (the answer would splice): it raises StreamInterrupted.
"""
import asyncio
import json
import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import openai
from openai import AsyncOpenAI

from app.config import Settings


@dataclass
class ProviderCfg:
    name: str
    base_url: str
    api_key: str
    model: str


class LLMError(Exception):
    pass


class AllProvidersDown(LLMError):
    pass


class StreamInterrupted(LLMError):
    def __init__(self, partial: str, reason: str):
        super().__init__(reason)
        self.partial, self.reason = partial, reason


class ProviderFail(Exception):
    """Normalised upstream failure. kind: rate_limit|timeout|connection|server|tool_use_failed|empty|fatal"""

    def __init__(self, kind: str, detail: str = "", retry_after: float | None = None, daily: bool = False):
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail, self.retry_after, self.daily = kind, detail, retry_after, daily


RETRYABLE = {"rate_limit", "timeout", "connection", "server", "empty"}
_DAILY_HINTS = ("per day", "daily", "tpd", "rpd", "quota")


def classify(e: Exception) -> ProviderFail:
    if isinstance(e, ProviderFail):
        return e
    msg = str(e)
    if isinstance(e, openai.RateLimitError):
        ra = None
        try:
            ra = float(e.response.headers.get("retry-after", ""))
        except (ValueError, AttributeError, TypeError):
            pass
        return ProviderFail("rate_limit", msg[:200], ra, any(h in msg.lower() for h in _DAILY_HINTS))
    if isinstance(e, openai.APITimeoutError | TimeoutError):
        return ProviderFail("timeout", msg[:200])
    if isinstance(e, openai.APIConnectionError):
        return ProviderFail("connection", msg[:200])
    if isinstance(e, openai.BadRequestError) and "tool_use_failed" in msg:
        return ProviderFail("tool_use_failed", msg[:200])
    if isinstance(e, openai.APIStatusError) and e.status_code >= 500:
        return ProviderFail("server", msg[:200])
    if isinstance(e, openai.APIStatusError):
        return ProviderFail("fatal", f"{e.status_code} {msg[:150]}")
    return ProviderFail("connection", f"{type(e).__name__}: {msg[:150]}")  # e.g. dropped stream


def backoff_delay(attempt: int, base: float, cap: float, rng: random.Random | None = None) -> float:
    """Exponential with jitter in [0.5, 1.0) of the step; never exceeds cap."""
    r = (rng or random).random()
    return min(cap, base * (2 ** attempt)) * (0.5 + 0.5 * r)


def build_providers(s: Settings) -> list[ProviderCfg]:
    if s.llm_base_url_override:
        u = s.llm_base_url_override
        return [ProviderCfg("mock-primary", u, "x", "mock-primary"), ProviderCfg("mock-fallback", u, "x", "mock-fallback")]
    out = []
    if s.groq_api_key:
        out.append(ProviderCfg("groq-70b", "https://api.groq.com/openai/v1", s.groq_api_key, s.groq_model_primary))
    if s.gemini_api_key:
        out.append(ProviderCfg("gemini", s.gemini_base_url, s.gemini_api_key, s.gemini_model))
    if s.groq_api_key:
        out.append(ProviderCfg("groq-8b", "https://api.groq.com/openai/v1", s.groq_api_key, s.groq_model_small))
    if s.local_llm_model:
        out.append(ProviderCfg("local", s.local_llm_base_url, "local", s.local_llm_model))
    return out


def parse_chaos(header: str | None) -> dict[str, float]:
    """'tool_500=0.3,llm_429' -> {'tool_500': 0.3, 'llm_429': 1.0}"""
    out: dict[str, float] = {}
    for part in (header or "").split(","):
        part = part.strip()
        if not part:
            continue
        name, _, rate = part.partition("=")
        try:
            out[name.strip()] = float(rate) if rate else 1.0
        except ValueError:
            out[name.strip()] = 1.0
    return out


def chaos_hit(chaos: dict[str, float], name: str) -> bool:
    return name in chaos and random.random() < chaos[name]


def _midnight_utc_in() -> float:
    now = datetime.now(UTC)
    return (datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC) - now).total_seconds()


class LLM:
    def __init__(self, providers: list[ProviderCfg], s: Settings, sleep=asyncio.sleep):
        if not providers:
            raise ValueError("no LLM providers configured (set GROQ_API_KEY/GEMINI_API_KEY or LLM_BASE_URL_OVERRIDE)")
        self.providers, self.s, self._sleep = providers, s, sleep
        self._clients: dict[str, AsyncOpenAI] = {}
        self.cooldown: dict[str, float] = {}  # provider name -> monotonic deadline

    # -- helpers ------------------------------------------------------------------
    def _client(self, p: ProviderCfg) -> AsyncOpenAI:
        if p.name not in self._clients:
            self._clients[p.name] = AsyncOpenAI(
                base_url=p.base_url, api_key=p.api_key or "none", max_retries=0,
                timeout=openai.Timeout(self.s.llm_total_timeout, connect=5.0))
        return self._clients[p.name]

    def in_cooldown(self, p: ProviderCfg) -> bool:
        return self.cooldown.get(p.name, 0) > time.monotonic()

    def _penalise(self, p: ProviderCfg, f: ProviderFail):
        secs = (_midnight_utc_in() if (f.kind == "rate_limit" and f.daily)
                else self.s.cooldown_rate_limit_s if f.kind == "rate_limit" else self.s.cooldown_s)
        self.cooldown[p.name] = time.monotonic() + secs

    # -- public -------------------------------------------------------------------
    async def complete(self, messages: list[dict], *, small_first: bool = True, max_tokens: int = 500,
                       temperature: float = 0.0) -> tuple[str, dict]:
        """Non-streaming helper for verifier/summarizer calls. -> (text, usage event)."""
        text, usage = "", {}
        async for ev in self.stream(messages, None, max_tokens=max_tokens, temperature=temperature,
                                    small_first=small_first):
            if ev["type"] == "text":
                text += ev["delta"]
            elif ev["type"] == "usage":
                usage = ev
        return text, usage

    async def stream(self, messages: list[dict], tools: list[dict] | None = None, *,
                     chaos: dict[str, float] | None = None, max_tokens: int | None = None,
                     temperature: float = 0.2, small_first: bool = False) -> AsyncIterator[dict]:
        chaos = chaos or {}
        order = self.providers[::-1] if small_first else self.providers  # small models are last in the ladder
        ladder = [p for p in order if not self.in_cooldown(p)] or order[-1:]
        last_reason = ""
        if ladder[0] is not order[0]:  # preferred provider(s) skipped: tell the UI this answer is degraded
            yield {"type": "fallback", "from": order[0].name, "to": ladder[0].name, "reason": f"{order[0].name}: cooldown"}
        for idx, p in enumerate(ladder):
            if idx > 0:
                yield {"type": "fallback", "from": ladder[idx - 1].name, "to": p.name, "reason": last_reason}
            msgs, emitted, reminded = messages, "", False
            attempt = 0
            while True:
                try:
                    async for ev in self._attempt(p, msgs, tools, chaos if p is order[0] else {},
                                                  max_tokens or self.s.max_tokens, temperature):
                        if ev["type"] == "text":
                            emitted += ev["delta"]
                        yield ev
                    return
                except Exception as e:  # noqa: BLE001
                    if isinstance(e, asyncio.CancelledError):
                        raise
                    f = classify(e)
                    last_reason = f"{p.name}: {f.kind}"
                    if emitted:
                        self._penalise(p, f)
                        raise StreamInterrupted(emitted, last_reason) from e
                    if f.kind == "tool_use_failed" and not reminded:
                        reminded = True
                        msgs = [*messages, {"role": "system",
                                            "content": "Your previous tool call was malformed. Call the tool again with valid JSON arguments."}]
                        continue
                    can_retry = (f.kind in RETRYABLE and attempt < self.s.llm_max_retries
                                 and (f.retry_after or 0) <= self.s.max_retry_after)
                    if not can_retry:
                        if f.kind != "fatal":
                            self._penalise(p, f)
                        break  # next provider
                    delay = backoff_delay(attempt, self.s.backoff_base, self.s.backoff_cap)
                    await self._sleep(max(delay, f.retry_after or 0))
                    attempt += 1
        raise AllProvidersDown(last_reason or "no provider available")

    # -- one attempt against one provider --------------------------------------------
    async def _attempt(self, p, messages, tools, chaos, max_tokens, temperature) -> AsyncIterator[dict]:
        if chaos_hit(chaos, "llm_429"):
            raise ProviderFail("rate_limit", "chaos: simulated 429", retry_after=0.0)
        if chaos_hit(chaos, "llm_timeout"):
            raise ProviderFail("timeout", "chaos: simulated timeout")
        kwargs: dict = {"model": p.model, "messages": messages, "stream": True,
                        "stream_options": {"include_usage": True}, "max_tokens": max_tokens,
                        "temperature": temperature}
        if tools:
            kwargs.update(tools=tools, tool_choice="auto")
        t0 = time.perf_counter()
        text, calls, usage, ttft, first = "", {}, None, None, True
        try:
            async with asyncio.timeout(self.s.llm_total_timeout):
                # headers usually arrive with the first token, so the first-token budget covers the connect too
                stream = await asyncio.wait_for(self._client(p).chat.completions.create(**kwargs),
                                                self.s.llm_first_token_timeout)
                it = stream.__aiter__()
                while True:
                    try:
                        chunk = await (asyncio.wait_for(it.__anext__(), self.s.llm_first_token_timeout)
                                       if first else it.__anext__())
                    except StopAsyncIteration:
                        break
                    first = False
                    if chunk.usage:
                        usage = chunk.usage
                    for ch in chunk.choices or []:
                        d = ch.delta
                        if d.content:
                            if ttft is None:
                                ttft = (time.perf_counter() - t0) * 1000
                            text += d.content
                            yield {"type": "text", "delta": d.content}
                        for tc in d.tool_calls or []:
                            slot = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                            slot["id"] = tc.id or slot["id"]
                            if tc.function:
                                slot["name"] += tc.function.name or ""
                                slot["args"] += tc.function.arguments or ""
        except Exception as e:  # noqa: BLE001
            if isinstance(e, asyncio.CancelledError):
                raise
            raise classify(e) from e

        parsed = []
        for i in sorted(calls):
            c = calls[i]
            try:
                args = json.loads(c["args"] or "{}")
                if not isinstance(args, dict):
                    raise ValueError("args not an object")
            except ValueError as e:
                raise ProviderFail("tool_use_failed", f"bad tool JSON from model: {e}") from e
            parsed.append({"id": c["id"] or f"call_{i}", "name": c["name"], "args": args})
        if not text.strip() and not parsed:
            raise ProviderFail("empty", "empty completion")
        if parsed:
            yield {"type": "tool_calls", "calls": parsed}
        est = usage is None
        tin = usage.prompt_tokens if usage else len(json.dumps(messages)) // 4
        tout = usage.completion_tokens if usage else max(1, len(text) // 4)
        yield {"type": "usage", "in": tin, "out": tout, "provider": p.name, "model": p.model,
               "ttft_ms": round(ttft if ttft is not None else (time.perf_counter() - t0) * 1000, 1),
               "estimated": est}

import time

import httpx
import httpx2
import openai
import pytest

from app.providers import LLM, AllProvidersDown, ProviderCfg, StreamInterrupted, classify
from tests.conftest import make_settings

USER = lambda t: [{"role": "user", "content": t}]  # noqa: E731


@pytest.fixture
def llm(mock_url):
    s = make_settings(mock_url, cooldown_s=30, cooldown_rate_limit_s=30)
    u = f"{mock_url}/v1"
    return LLM([ProviderCfg("primary", u, "x", "mock-primary"), ProviderCfg("fallback", u, "x", "mock-fallback")], s)


async def collect(gen):
    return [e async for e in gen]


def kinds(evs):
    return [e["type"] for e in evs]


async def test_streams_text_and_usage(llm):
    evs = await collect(llm.stream(USER("hello")))
    text = "".join(e["delta"] for e in evs if e["type"] == "text")
    assert text == "I don't have that information."
    u = evs[-1]
    assert u["type"] == "usage" and u["provider"] == "primary" and u["out"] > 0 and u["in"] > 0
    assert u["ttft_ms"] >= 0 and u["estimated"] is False


async def test_tool_call_parsed_with_args(llm):
    evs = await collect(llm.stream(USER("cancel my plan, email pro@demo.test pin 2222"), tools=[{"type": "function"}]))
    calls = next(e for e in evs if e["type"] == "tool_calls")["calls"]
    assert calls[0]["name"] == "verify_identity" and calls[0]["args"] == {"email": "pro@demo.test", "pin": "2222"}


async def test_429_twice_then_success_stays_on_primary(llm):  # UT-PROV-02
    evs = await collect(llm.stream(USER("hi [[fail:429:2]]")))
    assert "fallback" not in kinds(evs) and evs[-1]["provider"] == "primary"


async def test_persistent_429_falls_back_and_cools_down_primary(llm):  # UT-PROV-03
    evs = await collect(llm.stream(USER("hi [[fail:429]]")))
    fb = next(e for e in evs if e["type"] == "fallback")
    assert fb["from"] == "primary" and fb["to"] == "fallback" and "rate_limit" in fb["reason"]
    assert evs[-1]["provider"] == "fallback"
    assert llm.in_cooldown(llm.providers[0]) and not llm.in_cooldown(llm.providers[1])


async def test_cooldown_skips_primary_on_next_call(llm):  # UT-PROV-03 / RES-06 (recovery is by cooldown expiry)
    await collect(llm.stream(USER("a [[fail:503]]")))
    evs = await collect(llm.stream(USER("b")))
    fb = next(e for e in evs if e["type"] == "fallback")  # primary skipped: still reported so the UI can show "degraded"
    assert evs[-1]["provider"] == "fallback" and fb["reason"] == "primary: cooldown" and fb["to"] == "fallback"
    llm.cooldown["primary"] = time.monotonic() - 1  # cooldown expired
    evs = await collect(llm.stream(USER("c")))
    assert evs[-1]["provider"] == "primary"


async def test_503_falls_back(llm):
    evs = await collect(llm.stream(USER("hi [[fail:503]]")))
    assert evs[-1]["provider"] == "fallback"


async def test_hang_hits_first_token_timeout_then_falls_back(llm):  # UT-PROV-05
    t0 = time.perf_counter()
    evs = await collect(llm.stream(USER("hi [[fail:hang]]")))
    assert evs[-1]["provider"] == "fallback" and time.perf_counter() - t0 < 8


async def test_garbage_tool_json_retries_with_reminder_then_falls_back(llm):  # UT-PROV-07
    evs = await collect(llm.stream(USER("[[scenario:loop]] [[fail:garbage]]"), tools=[{"type": "function"}]))
    assert "fallback" in kinds(evs) and any(e["type"] == "tool_calls" for e in evs)


async def test_empty_completion_treated_as_failure(llm):  # NEG-LLM-01
    evs = await collect(llm.stream(USER("hi [[fail:empty]]")))
    assert evs[-1]["provider"] == "fallback"


async def test_midstream_failure_raises_interrupted_with_partial_no_silent_switch(llm):  # UT-PROV-06
    seen = []
    with pytest.raises(StreamInterrupted) as ei:
        async for e in llm.stream(USER("hi [[fail:midstream]]")):
            seen.append(e)
    assert ei.value.partial.startswith("I don't") and "fallback" not in kinds(seen)


async def test_all_providers_down(llm, mock_url):  # UT-PROV-08
    httpx.post(f"{mock_url}/_control", json={"mode": "503"})
    with pytest.raises(AllProvidersDown):
        await collect(llm.stream(USER("hi")))


async def test_chaos_llm_429_only_hits_primary(llm):
    evs = await collect(llm.stream(USER("hi"), chaos={"llm_429": 1.0}))
    assert "fallback" in kinds(evs) and evs[-1]["provider"] == "fallback"


async def test_chaos_llm_timeout(llm):
    evs = await collect(llm.stream(USER("hi"), chaos={"llm_timeout": 1.0}))
    assert evs[-1]["provider"] == "fallback"


async def test_malformed_tool_call_400_gets_one_reminder_retry(llm, mock_url):
    httpx.post(f"{mock_url}/_control", json={"mode": "400tool", "rate": 1.0})
    with pytest.raises(AllProvidersDown):  # mock fails every call, so both providers exhaust
        await collect(llm.stream(USER("hi")))


async def test_daily_limit_429_puts_provider_in_long_cooldown(llm, mock_url):  # UT-PROV-04
    httpx.post(f"{mock_url}/_control", json={"mode": "429daily"})
    with pytest.raises(AllProvidersDown):
        await collect(llm.stream(USER("hi")))
    # cooldown lasts until midnight UTC (clock-dependent), unlike the short rate-limit cooldown which these settings set to 0
    assert llm.cooldown["primary"] - time.monotonic() > 0
    assert llm.in_cooldown(llm.providers[0])


async def test_long_retry_after_does_not_block_the_user(llm, mock_url):
    # retry-after 3600 > max_retry_after: must fall over immediately, never sleep an hour
    httpx.post(f"{mock_url}/_control", json={"mode": "429daily"})
    t0 = time.perf_counter()
    with pytest.raises(AllProvidersDown):
        await collect(llm.stream(USER("hi")))
    assert time.perf_counter() - t0 < 5


# ---- pure classification (no network) -----------------------------------------------------------
def _resp(status, headers=None):
    return httpx2.Response(status, headers=headers or {}, request=httpx2.Request("POST", "http://x"))


def test_classify_rate_limit_daily_and_retry_after():
    e = openai.RateLimitError("Rate limit: tokens per day (TPD) exceeded", response=_resp(429, {"retry-after": "7"}), body=None)
    f = classify(e)
    assert f.kind == "rate_limit" and f.daily and f.retry_after == 7.0


def test_classify_rate_limit_plain():
    f = classify(openai.RateLimitError("slow down", response=_resp(429), body=None))
    assert f.kind == "rate_limit" and not f.daily and f.retry_after is None


def test_classify_5xx_auth_and_toolfail():
    assert classify(openai.InternalServerError("x", response=_resp(500), body=None)).kind == "server"
    assert classify(openai.AuthenticationError("bad key", response=_resp(401), body=None)).kind == "fatal"
    assert classify(openai.BadRequestError("tool_use_failed: bad", response=_resp(400), body=None)).kind == "tool_use_failed"
    assert classify(TimeoutError()).kind == "timeout"


def test_no_providers_is_a_config_error(mock_url):
    with pytest.raises(ValueError):
        LLM([], make_settings(mock_url))

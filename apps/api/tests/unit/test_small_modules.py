import json
import time

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.events import Event, sse_format
from app.pricing import est_cost
from app.providers import backoff_delay, chaos_hit, parse_chaos
from app.session import TokenError, make_token, verify_token
from app.tracing import Tracer, redact, redact_obj

SID = "6f1d1c52-3c1e-4c58-9d0f-0f1a2b3c4d5e"


# ---- session tokens (UT-AUTH) -----------------------------------------------------------------
def test_token_roundtrip():
    assert verify_token("s", make_token("s", SID, 60)) == SID


def test_token_wrong_secret():
    with pytest.raises(TokenError):
        verify_token("other", make_token("s", SID, 60))


def test_token_expired():
    t = make_token("s", SID, 10, now=1000)
    with pytest.raises(TokenError, match="expired"):
        verify_token("s", t, now=1011)
    assert verify_token("s", t, now=1005) == SID


def test_token_tampered_session_id():
    t = make_token("s", SID, 60)
    forged = t.replace(SID, "11111111-1111-4111-8111-111111111111")
    with pytest.raises(TokenError):
        verify_token("s", forged)


@pytest.mark.parametrize("bad", ["", "garbage", "v1.a.b.c", "v1..1.x", "v2." + SID + ".9999999999.abc", "a.b"])
def test_token_malformed(bad):
    with pytest.raises(TokenError):
        verify_token("s", bad)


# ---- pricing (UT-TRACE-02/03) -------------------------------------------------------------------
def test_cost_matches_hand_calc():
    assert est_cost("llama-3.3-70b-versatile", 1000, 500) == round((1000 * 0.59 + 500 * 0.79) / 1e6, 6)
    assert est_cost("llama-3.1-8b-instant", 2_000_000, 0) == 0.1
    assert est_cost("gemini-2.0-flash", 0, 1_000_000) == 0.4


def test_unknown_model_cost_is_none_not_wrong():
    assert est_cost("some-new-model", 100, 100) is None


# ---- tracing (UT-TRACE-01/04/05) --------------------------------------------------------------------
def test_nested_spans_parents_and_durations():
    tr = Tracer()
    with tr.span("outer"):
        with tr.span("inner", k=1) as sp:
            sp.set(extra=True)
            time.sleep(0.01)
    outer, inner = tr.spans
    assert inner.parent == "outer" and outer.parent is None
    assert inner.attrs == {"k": 1, "extra": True} and inner.duration_ms >= 9
    assert outer.duration_ms >= inner.duration_ms and inner.start_ms >= outer.start_ms


def test_span_records_exception_and_reraises():
    tr = Tracer()
    with pytest.raises(ValueError), tr.span("boom"):
        raise ValueError("bad")
    assert tr.spans[0].status == "error" and "ValueError: bad" in tr.spans[0].error


def test_redaction_masks_pin_and_email():
    out = redact("my email is jane@corp.com and my PIN is 2222")
    assert "jane@corp.com" not in out and "2222" not in out and "PIN is ****" in out
    assert redact_obj({"pin": "2222", "email": "a@b.co", "nested": ["pin 1234"]}) == {
        "pin": "****", "email": "***@***", "nested": ["pin ****"]}


# ---- backoff property (UT-PROV-09) ---------------------------------------------------------------------
@given(st.integers(0, 30), st.floats(0.001, 5), st.floats(0.01, 20))
def test_backoff_bounded_and_monotonic_in_expectation(attempt, base, cap):
    d = backoff_delay(attempt, base, cap)
    assert 0 < d <= cap
    assert backoff_delay(attempt, base, cap) <= min(cap, base * 2 ** attempt) + 1e-9


# ---- chaos header parsing -----------------------------------------------------------------------------
def test_parse_chaos():
    assert parse_chaos("tool_500=0.3, llm_429 ,bad=x,") == {"tool_500": 0.3, "llm_429": 1.0, "bad": 1.0}
    assert parse_chaos(None) == {} and parse_chaos("") == {}


def test_chaos_hit_rates():
    assert chaos_hit({"a": 1.0}, "a") and not chaos_hit({"a": 1.0}, "b") and not chaos_hit({"a": 0.0}, "a")


# ---- SSE framing / event contract (CT-01) -------------------------------------------------------------
def test_sse_format_roundtrip():
    ev = Event(seq=3, type="token", data={"delta": "héllo\nworld"})
    frame = sse_format(ev)
    assert frame.startswith("id: 3\nevent: token\ndata: ") and frame.endswith("\n\n")
    assert json.loads(frame.split("data: ")[1])["delta"] == "héllo\nworld"  # newlines are JSON-escaped, frame intact


def test_unknown_event_type_rejected_by_contract():
    with pytest.raises(ValueError):
        Event(seq=0, type="nonsense", data={})

"""FUZZ: schema-driven (Schemathesis) and payload-driven (Hypothesis) abuse of a live server. Invariant: never a 5xx, never a stack trace."""
import httpx
import pytest
import schemathesis
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

pytestmark = pytest.mark.db


@pytest.fixture
def schema(api_url):
    spec = httpx.get(f"{api_url}/openapi.json").json()
    spec["openapi"] = "3.0.3"  # FastAPI emits 3.1; the constructs it uses here are 3.0-compatible and Schemathesis 3 needs 3.0
    return schemathesis.from_dict(spec, base_url=api_url)


lazy = schemathesis.from_pytest_fixture("schema")


@lazy.parametrize()
@settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
def test_openapi_contract_never_5xx_and_errors_are_json(case):
    r = case.call()
    assert r.status_code < 500, f"{case.method} {case.path} -> {r.status_code}: {r.text[:200]}"
    if r.status_code >= 400:
        body = r.json()
        assert "error" in body and "Traceback" not in r.text


@pytest.fixture(scope="module")
def live(api_url):
    with httpx.Client(base_url=api_url, timeout=60) as c:
        j = c.post("/v1/sessions").json()
        yield c, j["session_id"], {"Authorization": f"Bearer {j['token']}"}


@settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
@given(msg=st.text(max_size=3000))
def test_arbitrary_message_text_is_handled(live, msg):
    c, sid, h = live
    r = c.post("/v1/chat/stream", json={"session_id": sid, "message": msg}, headers=h)
    assert r.status_code in (200, 422), r.text[:200]
    if r.status_code == 200:
        assert "event: done" in r.text or "event: error" in r.text
        assert "Traceback" not in r.text


@settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
@given(body=st.one_of(st.none(), st.integers(), st.lists(st.integers()), st.dictionaries(st.text(max_size=8), st.text(max_size=20), max_size=4)))
def test_malformed_json_shapes_are_422_not_500(live, body):
    c, _, h = live
    r = c.post("/v1/chat/stream", json=body, headers=h)
    assert r.status_code in (422, 401, 403), r.status_code


@settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
@given(token=st.text(alphabet=st.characters(min_codepoint=33, max_codepoint=126), min_size=1, max_size=120))
def test_garbage_bearer_tokens_are_401(live, token):
    c, sid, _ = live
    r = c.get(f"/v1/sessions/{sid}/messages", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code in (400, 401, 422)

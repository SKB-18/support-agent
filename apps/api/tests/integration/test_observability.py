import json
import logging

import pytest

from tests.conftest import chat

pytestmark = pytest.mark.db


async def test_request_id_is_generated_echoed_and_bounded(client):
    r = await client.get("/v1/meta")
    assert len(r.headers["x-request-id"]) == 12
    r = await client.get("/v1/meta", headers={"X-Request-ID": "trace-abc"})
    assert r.headers["x-request-id"] == "trace-abc"
    r = await client.get("/v1/meta", headers={"X-Request-ID": "x" * 500})
    assert len(r.headers["x-request-id"]) == 64
    e = await client.get("/v1/sessions/nope/messages")  # error responses carry it too
    assert e.headers["x-request-id"]


async def test_access_log_is_json_without_message_content_or_probes(client, session):
    records = []

    class H(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    h = H()
    logging.getLogger("access").addHandler(h)
    try:
        await client.get("/healthz")
        await chat(client, session, "What happens if my payment fails? SECRET-MARKER-123")
    finally:
        logging.getLogger("access").removeHandler(h)
    lines = [json.loads(m) for m in records]
    assert not any(line["path"] == "/healthz" for line in lines)
    chat_line = next(line for line in lines if line["path"] == "/v1/chat/stream")
    assert chat_line["status"] == 200 and chat_line["ms"] >= 0 and chat_line["rid"]
    assert "SECRET-MARKER-123" not in "".join(records)


async def test_stats_reflect_real_turns_and_leak_nothing(client, session):
    before = (await client.get("/v1/stats")).json()
    await chat(client, session, "What happens if my payment fails?")
    after = (await client.get("/v1/stats")).json()
    assert after["turns"] == before["turns"] + 1
    assert after["by_status"].get("done", 0) == before["by_status"].get("done", 0) + 1
    assert after["latency_ms"]["p50"] > 0 and after["tokens_in"] >= before["tokens_in"]
    assert "session" not in json.dumps(after).lower()

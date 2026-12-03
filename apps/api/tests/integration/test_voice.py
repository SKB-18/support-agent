"""Voice transport over a real WebSocket: STT (mock Whisper) -> same agent core -> events + final answer."""
import asyncio
import base64
import json

import httpx
import pytest
import websockets

from tests.conftest import chat, text_of

pytestmark = pytest.mark.db
FAQ = "What happens if my payment fails?"
HERO = "I want to cancel my annual plan and get a refund. My email is pro@demo.test and my PIN is 2222."


def ws_url(api_url, token, chaos=""):
    return api_url.replace("http", "ws") + f"/v1/voice?token={token}" + (f"&chaos={chaos}" if chaos else "")


def audio(text: str) -> dict:  # mock Whisper treats the bytes as the utterance text; pad past the min size
    raw = (text + " " * 200).encode()
    return {"type": "utterance", "mime": "audio/webm", "data": base64.b64encode(raw).decode()}


async def token_of(session):
    return session["headers"]["Authorization"].split()[1]


async def collect(ws, until, timeout=40):
    out = []
    async with asyncio.timeout(timeout):
        while True:
            m = json.loads(await ws.recv())
            out.append(m)
            if until(m, out):
                return out


answered = lambda m, out: m["type"] == "state" and m["state"] == "listening" and any(x["type"] == "answer" for x in out)  # noqa: E731


async def test_text_turn_streams_events_and_final_answer(api_url, session):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        assert json.loads(await ws.recv()) == {"type": "state", "state": "listening"}
        await ws.send(json.dumps({"type": "text", "text": FAQ}))
        msgs = await collect(ws, answered)
    types = [m["type"] for m in msgs]
    assert types[:2] == ["transcript", "state"] or "transcript" in types
    assert next(m for m in msgs if m["type"] == "transcript")["text"] == FAQ
    assert any(m["type"] == "event" and m["event"]["type"] == "sources" for m in msgs)
    ans = next(m for m in msgs if m["type"] == "answer")
    assert len(ans["text"]) > 10


async def test_audio_utterance_is_transcribed_then_answered(api_url, session):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        await ws.recv()
        await ws.send(json.dumps(audio(FAQ)))
        msgs = await collect(ws, answered)
    assert next(m for m in msgs if m["type"] == "transcript")["text"] == FAQ
    assert any(m.get("state") == "transcribing" for m in msgs)


async def test_memory_is_shared_between_voice_and_chat(api_url, client, session):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "text", "text": HERO}))
        await collect(ws, answered)
    r = await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])
    j = r.json()
    assert j["identity"]["verified"] is True  # identity established by voice...
    assert [m["modality"] for m in j["messages"]][:2] == ["voice", "voice"]
    ev, _ = await chat(client, session, "thanks, what happens if my payment fails?")  # ...and usable in chat
    assert text_of(ev)
    j = (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()
    assert {m["modality"] for m in j["messages"]} == {"voice", "chat"}


async def test_bad_token_is_rejected(api_url):
    with pytest.raises(Exception):  # noqa: B017
        async with websockets.connect(ws_url(api_url, "v1.bad.token.sig")) as ws:
            await ws.recv()
            await ws.recv()


async def test_stt_outage_is_reported_and_session_stays_usable(api_url, mock_url, session):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        await ws.recv()
        httpx.post(f"{mock_url}/_control", json={"stt": "down"})
        await ws.send(json.dumps(audio(FAQ)))
        msgs = await collect(ws, lambda m, o: m["type"] == "state" and m["state"] == "listening" and len(o) > 1)
        err = next(m for m in msgs if m["type"] == "stt_error")
        assert err["retryable"] is True
        httpx.post(f"{mock_url}/_control", json={"stt": None})
        await ws.send(json.dumps(audio(FAQ)))
        assert any(m["type"] == "answer" for m in await collect(ws, answered))


@pytest.mark.parametrize("payload,retryable", [
    ({"type": "utterance", "data": "!!!not base64!!!"}, False),
    ({"type": "utterance", "data": base64.b64encode(b"tiny").decode()}, False),
])
async def test_bad_audio_is_rejected_cleanly(api_url, session, payload, retryable):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        await ws.recv()
        await ws.send(json.dumps(payload))
        msgs = await collect(ws, lambda m, o: m["type"] == "stt_error")
        assert msgs[-1]["retryable"] is retryable


async def test_garbage_and_unknown_messages_do_not_crash(api_url, session):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "nope"}))
        assert (await collect(ws, lambda m, o: m["type"] == "error"))[-1]["type"] == "error"
        await ws.send(json.dumps({"type": "text", "text": "   "}))
        assert (await collect(ws, lambda m, o: m["type"] == "stt_error"))[-1]["retryable"] is True
        await ws.send(json.dumps({"type": "text", "text": FAQ}))
        assert any(m["type"] == "answer" for m in await collect(ws, answered))


async def test_interrupt_cancels_the_turn_and_marks_it(api_url, client, session):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "text", "text": "[[scenario:slow]] go"}))
        await collect(ws, lambda m, o: m["type"] == "event")  # turn is really running
        await ws.send(json.dumps({"type": "interrupt"}))
        msgs = await collect(ws, lambda m, o: m["type"] == "state" and m["state"] == "listening")
        assert not any(m["type"] == "answer" for m in msgs)
    j = (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()
    assert [t["status"] for t in j["turns"]] == ["cancelled"]
    assert not any(m["role"] == "assistant" for m in j["messages"])  # buffer mode: nothing unverified was ever stored/spoken


async def test_barge_in_new_utterance_supersedes_the_running_turn(api_url, session):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "text", "text": "[[scenario:slow]] go"}))
        await collect(ws, lambda m, o: m["type"] == "state" and m["state"] == "thinking")
        await ws.send(json.dumps({"type": "text", "text": FAQ}))
        msgs = await collect(ws, lambda m, o: m["type"] == "answer")
        assert msgs[-1]["text"]


async def test_disconnect_mid_turn_cancels_server_work(api_url, client, session):
    async with websockets.connect(ws_url(api_url, await token_of(session))) as ws:
        await ws.recv()
        await ws.send(json.dumps({"type": "text", "text": "[[scenario:slow]] go"}))
        await collect(ws, lambda m, o: m["type"] == "event")
    await asyncio.sleep(1.5)
    j = (await client.get(f"/v1/sessions/{session['id']}/messages", headers=session["headers"])).json()
    assert [t["status"] for t in j["turns"]] == ["cancelled"]


async def test_foreign_origin_is_rejected(api_url, session):
    with pytest.raises(Exception):  # noqa: B017
        async with websockets.connect(ws_url(api_url, await token_of(session)), origin="https://evil.example") as ws:
            await ws.recv()
            await ws.recv()

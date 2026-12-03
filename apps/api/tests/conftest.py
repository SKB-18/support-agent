import json
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import psycopg
import pytest
import uvicorn

import app.winloop  # noqa: F401  (must precede any async DB use on Windows)

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))  # makes `tools.mock_llm` importable

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.rag.ingest import DEFAULT_DIR, ingest  # noqa: E402


class _Server(threading.Thread):
    def __init__(self, asgi_app):
        super().__init__(daemon=True)
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.server = uvicorn.Server(uvicorn.Config(asgi_app, host="127.0.0.1", port=self.port, log_level="warning", proxy_headers=False))

    def run(self):
        self.server.run()

    def start_and_wait(self):
        self.start()
        for _ in range(300):
            if self.server.started:
                return f"http://127.0.0.1:{self.port}"
            time.sleep(0.1)
        raise RuntimeError("server did not start")

    def stop(self):
        self.server.should_exit = True
        self.join(timeout=10)


def make_settings(mock_url: str, **kw) -> Settings:
    base = dict(llm_base_url_override=f"{mock_url}/v1", tool_latency_scale=0, backoff_base=0.001, backoff_cap=0.01,
                llm_first_token_timeout=1.0, llm_total_timeout=15, stream_grace_s=0.6, heartbeat_s=5,
                session_secret="test-secret", cooldown_s=0.0, cooldown_rate_limit_s=0.0, gate_tau=0.58, allowed_origins="http://localhost:3000",
                rate_chat_per_min=0, rate_session_per_min=0, daily_turn_budget=0)
    base.update(kw)
    return Settings(**base)


@pytest.fixture(scope="session")
def mock_url():
    from tools.mock_llm.server import app as mock_app

    srv = _Server(mock_app)
    url = srv.start_and_wait()
    yield url
    srv.stop()


@pytest.fixture(autouse=True)
def _reset_mock(request):
    if "mock_url" in request.fixturenames:
        url = request.getfixturevalue("mock_url")
        httpx.post(f"{url}/_control", json={"mode": None, "rate": 1.0, "latency_ms": 0, "token_delay_ms": 0, "verifier": None, "stt": None})
    yield


@pytest.fixture(scope="session")
def db_ready():
    try:
        c = psycopg.connect(Settings().database_url, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("Postgres not running (docker compose up -d db)")
    ingest(DEFAULT_DIR, c)
    c.close()


@pytest.fixture(scope="session")
def api_url(mock_url, db_ready):
    srv = _Server(create_app(make_settings(mock_url)))
    url = srv.start_and_wait()
    yield url
    srv.stop()


@pytest.fixture
async def client(api_url):
    async with httpx.AsyncClient(base_url=api_url, timeout=30) as c:
        yield c


def parse_sse_line_stream(lines):
    """Helper used by tests: turns (event, data) pairs out of an iterable of SSE text lines."""
    ev, data = None, None
    for line in lines:
        if line.startswith("event:"):
            ev = line[6:].strip()
        elif line.startswith("data:"):
            data = json.loads(line[5:].strip())
        elif line == "" and ev:
            yield ev, data
            ev, data = None, None


@pytest.fixture
async def session(client):
    r = await client.post("/v1/sessions")
    assert r.status_code == 201
    j = r.json()
    return {"id": j["session_id"], "headers": {"Authorization": f"Bearer {j['token']}"}}


async def chat(client, session, text, chaos: str | None = None):
    """POST a turn and consume the whole SSE stream -> (events[(type,data)], turn_id)."""
    headers = dict(session["headers"])
    if chaos:
        headers["X-Chaos"] = chaos
    events = []
    async with client.stream("POST", "/v1/chat/stream", json={"session_id": session["id"], "message": text},
                             headers=headers) as r:
        assert r.status_code == 200, await r.aread()
        turn_id = r.headers["x-turn-id"]
        lines = []
        async for line in r.aiter_lines():
            lines.append(line)
            if line == "":
                events += list(parse_sse_line_stream(lines))
                lines = []
    return events, turn_id


def types(events):
    return [t for t, _ in events]


def of(events, type_):
    return [d for t, d in events if t == type_]


def text_of(events):
    return "".join(d["delta"] for d in of(events, "token"))

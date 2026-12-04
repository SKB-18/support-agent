import asyncio
import base64
import binascii
import hashlib
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, field_validator

import app.winloop  # noqa: F401  (must come first: psycopg async on Windows)
from app.agent import Deps
from app.config import Settings
from app.config import settings as default_settings
from app.events import SSE_HEARTBEAT, sse_format
from app.limits import Budget, Limiter
from app.pricing import PRICES
from app.providers import LLM, build_providers, parse_chaos
from app.rag.embed import embed_query
from app.rag.retriever import retrieve
from app.session import PGActionStore, PGTicketStore, Store, TokenError, make_token, verify_token
from app.tools import DEMO_ACCOUNTS
from app.turns import Turn, TurnManager
from app.voice import SttError, transcribe

SCHEMA = (Path(__file__).parent / "db" / "schema.sql").read_text(encoding="utf-8")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ChatBody(BaseModel):
    session_id: str
    message: str

    @field_validator("message")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("message must not be empty")
        if _CONTROL.search(v):
            raise ValueError("message contains control characters")
        return v


def create_app(s: Settings | None = None, llm: LLM | None = None) -> FastAPI:
    s = s or default_settings

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = AsyncConnectionPool(s.database_url, min_size=1, max_size=s.db_pool_size, open=False, timeout=10,
                                   kwargs={"autocommit": True})
        await pool.open(wait=True, timeout=30)
        async with pool.connection() as c:
            await c.execute(SCHEMA)
        await asyncio.to_thread(embed_query, "warm-up")  # load the embedding model now, not on the first user's request
        store = Store(pool)

        async def retriever(query: str, tiers: list[str]):
            async with pool.connection() as conn:
                return await retrieve(conn, query, tiers, s.retrieve_k)

        deps = Deps(llm=llm or LLM(build_providers(s), s), retriever=retriever, actions=PGActionStore(pool),
                    tickets=PGTicketStore(pool), settings=s)
        app.state.pool, app.state.store = pool, store
        app.state.manager = TurnManager(deps, store)
        yield
        await pool.close()

    app = FastAPI(title="Support Agent API", version="1.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in s.allowed_origins.split(",") if o.strip()],
                       allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Turn-Id", "X-Request-ID"])

    limiter, budget = Limiter(), Budget(s.daily_turn_budget)

    def client_ip(request: Request | WebSocket) -> str:
        if s.trust_proxy and (xff := request.headers.get("x-forwarded-for")):
            return xff.split(",")[0].strip()
        return request.client.host if request.client else "?"

    def guard(request: Request | WebSocket, kind: str, per_min: int, spend: bool = False):
        wait = limiter.check(f"{kind}:{client_ip(request)}", per_min)
        if wait:
            raise HTTPException(429, f"too many requests, retry in {int(wait)}s", headers={"Retry-After": str(int(wait))})
        if spend and not budget.take():
            raise HTTPException(429, "the demo's daily capacity has been reached, please try again tomorrow",
                                headers={"Retry-After": "3600"})

    access = logging.getLogger("access")
    if not access.handlers:  # one JSON line per request on stdout (HF/Docker log viewers pick it up)
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(message)s"))
        access.addHandler(h)
        access.setLevel(logging.INFO)
        access.propagate = False

    @app.middleware("http")
    async def request_id_and_log(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        resp = await call_next(request)
        resp.headers["X-Request-ID"] = rid
        if request.url.path not in ("/healthz", "/readyz"):  # probes/keep-warm would drown the log
            access.info(json.dumps({"rid": rid, "method": request.method, "path": request.url.path, "status": resp.status_code,
                                    "ms": round((time.perf_counter() - t0) * 1000, 1)}))
        return resp

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                             "Cross-Origin-Resource-Policy": "same-site"})
        return resp

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        if int(request.headers.get("content-length") or 0) > 64_000:
            return JSONResponse({"error": {"code": 413, "message": "request too large"}}, status_code=413)
        return await call_next(request)

    @app.exception_handler(HTTPException)
    async def http_err(_: Request, e: HTTPException):
        return JSONResponse({"error": {"code": e.status_code, "message": e.detail}}, status_code=e.status_code,
                            headers=e.headers)

    @app.exception_handler(RequestValidationError)
    async def val_err(_: Request, e: RequestValidationError):
        msg = "; ".join(f"{'.'.join(str(p) for p in x['loc'][1:])}: {x['msg']}" for x in e.errors())
        return JSONResponse({"error": {"code": 422, "message": msg}}, status_code=422)

    # ---- auth helpers ---------------------------------------------------------------
    def token_session(request: Request) -> str:
        h = request.headers.get("authorization", "")
        if not h.lower().startswith("bearer "):
            raise HTTPException(401, "missing bearer token")
        try:
            return verify_token(s.session_secret, h[7:].strip(), None)
        except TokenError as e:
            raise HTTPException(401, f"invalid token ({e})") from e

    async def authed(request: Request, session_id: str) -> str:
        sid = token_session(request)
        if sid != session_id:
            raise HTTPException(403, "token does not belong to this session")
        if await request.app.state.store.get_state(sid) is None:
            raise HTTPException(404, "session not found")
        return sid

    # ---- routes ---------------------------------------------------------------------
    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/readyz")
    async def readyz(request: Request):
        try:
            async with request.app.state.pool.connection() as c:
                await c.execute("SELECT 1")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, f"db unavailable: {type(e).__name__}") from e
        return {"ok": True}

    @app.get("/v1/meta")
    async def meta():
        return {"demo_accounts": DEMO_ACCOUNTS, "models": list(PRICES), "chaos_enabled": s.chaos_enabled,
                "max_message_chars": s.max_message_chars, "gate_tau": s.gate_tau}

    @app.get("/v1/stats")
    async def stats(request: Request):
        return request.app.state.manager.stats.snapshot(budget.used, s.daily_turn_budget)

    @app.post("/v1/sessions", status_code=201)
    async def create_session(request: Request):
        guard(request, "session", s.rate_session_per_min)
        ip = hashlib.sha256(f"{s.session_secret}|{request.client.host if request.client else ''}".encode()).hexdigest()[:16]
        sid = await request.app.state.store.create_session(ip)
        return {"session_id": sid, "token": make_token(s.session_secret, sid, s.token_ttl_s)}

    @app.get("/v1/sessions/{session_id}/messages")
    async def get_messages(request: Request, session_id: str):
        sid = await authed(request, session_id)
        st = request.app.state.store
        state = await st.get_state(sid) or {}
        return {"messages": await st.messages(sid), "turns": await st.list_turns(sid), "summary": state.get("summary"),
                "identity": {"verified": bool(state.get("verified_user_id")), "user_id": state.get("verified_user_id"),
                             "tier": state.get("tier")}}

    @app.delete("/v1/sessions/{session_id}", status_code=204)
    async def delete_session(request: Request, session_id: str):
        sid = await authed(request, session_id)
        active = request.app.state.manager.active.get(sid)
        if active:
            await request.app.state.manager.cancel(active)
        await request.app.state.store.delete_session(sid)

    def stream_response(mgr: TurnManager, turn: Turn, after: int) -> StreamingResponse:
        async def gen():
            turn.consumers += 1
            try:
                async for ev in turn.tail(after, s.heartbeat_s):
                    yield SSE_HEARTBEAT if ev is None else sse_format(ev)
            finally:
                turn.consumers -= 1
                if turn.consumers == 0 and not turn.done:
                    mgr.detach_later(turn)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-Turn-Id": turn.id})

    @app.post("/v1/chat/stream")
    async def chat_stream(request: Request, body: ChatBody):
        if len(body.message) > s.max_message_chars:
            raise HTTPException(422, f"message too long (max {s.max_message_chars} characters)")
        sid = await authed(request, body.session_id)
        guard(request, "chat", s.rate_chat_per_min, spend=True)
        chaos = parse_chaos(request.headers.get("x-chaos")) if s.chaos_enabled else {}
        mgr: TurnManager = request.app.state.manager
        turn = await mgr.start(sid, body.message, chaos)
        return stream_response(mgr, turn, 0)

    def own_turn(request: Request, turn_id: str) -> Turn:
        sid = token_session(request)
        t = request.app.state.manager.get(turn_id)
        if not t:
            raise HTTPException(404, "turn not found or expired")
        if t.session_id != sid:
            raise HTTPException(403, "turn belongs to another session")
        return t

    @app.get("/v1/turns/{turn_id}/events")
    async def turn_events(request: Request, turn_id: str, after: int = Query(0, ge=0)):
        return stream_response(request.app.state.manager, own_turn(request, turn_id), after)

    @app.post("/v1/turns/{turn_id}/cancel")
    async def cancel_turn(request: Request, turn_id: str):
        t = own_turn(request, turn_id)
        await request.app.state.manager.cancel(t)
        return {"turn_id": t.id, "status": t.status}

    @app.get("/v1/turns/{turn_id}")
    async def get_turn(request: Request, turn_id: str):
        sid = token_session(request)
        row = await request.app.state.store.get_turn(turn_id)
        if not row:
            raise HTTPException(404, "turn not found")
        if row["session_id"] != sid:
            raise HTTPException(403, "turn belongs to another session")
        return row


    @app.websocket("/v1/voice")
    async def voice(ws: WebSocket, token: str = "", chaos: str = ""):
        """Voice transport. Client VAD sends whole utterances; we STT -> same agent core (buffer mode) -> events.
        Client -> {type:utterance,mime,data(b64)} | {type:text,text} | {type:interrupt}
        Server -> {type:state|transcript|event|answer|stt_error|error, ...}"""
        try:
            sid = verify_token(s.session_secret, token, None)
        except TokenError:
            await ws.close(code=4401)
            return
        if ws.headers.get("origin") and ws.headers["origin"] not in [o.strip() for o in s.allowed_origins.split(",")]:
            await ws.close(code=4403)
            return
        await ws.accept()
        mgr: TurnManager = ws.app.state.manager
        chaos_cfg = parse_chaos(chaos) if s.chaos_enabled else {}
        pump: asyncio.Task | None = None

        async def send(type_: str, **kw):
            await ws.send_json({"type": type_, **kw})

        async def run(text: str):
            turn = await mgr.start(sid, text, chaos_cfg, "voice")
            await send("state", state="thinking")
            answer = ""
            async for ev in turn.tail(0, s.heartbeat_s):
                if ev is None:
                    continue
                await send("event", event=ev.model_dump(mode="json"))
                if ev.type == "token":
                    answer += ev.data.get("delta", "")
                elif ev.type == "retract":
                    answer = ""
            if answer.strip() and turn.status != "cancelled":
                await send("answer", text=answer, turn_id=turn.id)
            await send("state", state="listening")

        async def interrupt():
            nonlocal pump
            active = mgr.active.get(sid)
            if active and not active.done:
                await mgr.cancel(active)
            if pump and not pump.done():
                await asyncio.wait({pump}, timeout=3)
            await send("state", state="listening")

        try:
            await send("state", state="listening")
            while True:
                msg = json.loads(await ws.receive_text())
                kind = msg.get("type")
                if kind == "interrupt":
                    await interrupt()
                    continue
                if kind not in ("utterance", "text"):
                    await send("error", message="unknown message type")
                    continue
                if kind == "text":
                    text = str(msg.get("text", "")).strip()
                else:
                    try:
                        audio = base64.b64decode(msg.get("data", ""), validate=True)
                        await send("state", state="transcribing")
                        text = await transcribe(s, audio, str(msg.get("mime", "audio/webm")))
                    except (binascii.Error, ValueError):
                        await send("stt_error", message="could not decode audio", retryable=False)
                        continue
                    except SttError as e:
                        await send("stt_error", message=str(e), retryable=e.retryable)
                        await send("state", state="listening")
                        continue
                if not text or len(text) > s.max_message_chars or _CONTROL.search(text):
                    await send("stt_error", message="I didn't catch that", retryable=True)
                    await send("state", state="listening")
                    continue
                try:
                    guard(ws, "chat", s.rate_chat_per_min, spend=True)
                except HTTPException as e:
                    await send("error", message=e.detail, retry_after=int((e.headers or {}).get("Retry-After", 60)))
                    continue
                await interrupt()  # a new utterance always supersedes the previous turn (barge-in)
                await send("transcript", role="user", text=text)
                pump = asyncio.create_task(run(text))
        except (WebSocketDisconnect, json.JSONDecodeError):
            pass
        finally:
            active = mgr.active.get(sid)
            if active and not active.done:
                await mgr.cancel(active)
            if pump:
                pump.cancel()

    return app


app = create_app()

"""Signed session tokens + Postgres-backed sessions, messages, actions and tickets."""
import hashlib
import hmac
import json
import time
import uuid

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool


class TokenError(Exception):
    pass


def _sig(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()[:32]


def make_token(secret: str, session_id: str, ttl_s: int, now: float | None = None) -> str:
    exp = int((now or time.time()) + ttl_s)
    p = f"{session_id}.{exp}"
    return f"v1.{p}.{_sig(secret, p)}"


def verify_token(secret: str, token: str, now: float | None = None) -> str:
    """-> session_id, or raises TokenError (tampered / expired / malformed)."""
    try:
        ver, sid, exp, sig = token.split(".")
        uuid.UUID(sid)
        exp_i = int(exp)
    except ValueError as e:
        raise TokenError("malformed") from e
    if ver != "v1" or not hmac.compare_digest(sig, _sig(secret, f"{sid}.{exp}")):
        raise TokenError("bad signature")
    if exp_i < (now or time.time()):
        raise TokenError("expired")
    return sid


class Store:
    """All DB access for the API. `pool` is an open AsyncConnectionPool."""

    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def create_session(self, ip_hash: str | None = None) -> str:
        sid = str(uuid.uuid4())
        async with self.pool.connection() as c:
            await c.execute("INSERT INTO sessions (id, ip_hash, state) VALUES (%s,%s,%s)", (sid, ip_hash, Jsonb({})))
        return sid

    async def get_state(self, sid: str) -> dict | None:
        async with self.pool.connection() as c:
            cur = await c.execute("UPDATE sessions SET last_seen=now() WHERE id=%s RETURNING state", (sid,))
            row = await cur.fetchone()
        return row[0] if row else None

    async def save_state(self, sid: str, state: dict):
        async with self.pool.connection() as c:
            await c.execute("UPDATE sessions SET state=%s WHERE id=%s", (Jsonb(state), sid))

    async def delete_session(self, sid: str):
        async with self.pool.connection() as c:
            await c.execute("DELETE FROM sessions WHERE id=%s", (sid,))
            await c.execute("DELETE FROM tickets WHERE session_id=%s", (sid,))

    async def add_message(self, sid: str, role: str, content: str, turn_id: str | None = None,
                          modality: str = "chat", interrupted: bool = False):
        async with self.pool.connection() as c:
            await c.execute(
                "INSERT INTO messages (session_id,turn_id,role,content,modality,interrupted) VALUES (%s,%s,%s,%s,%s,%s)",
                (sid, turn_id, role, content, modality, interrupted))

    async def messages(self, sid: str, limit: int | None = None, after_id: int = 0) -> list[dict]:
        cols = "id,role,content,modality,interrupted,turn_id::text,created_at"
        base = f"SELECT {cols} FROM messages WHERE session_id=%s AND id>%s AND role IN ('user','assistant')"
        q = (f"SELECT * FROM ({base} ORDER BY id DESC LIMIT {int(limit)}) t ORDER BY id" if limit
             else base + " ORDER BY id")
        async with self.pool.connection() as c:
            cur = await c.execute(q, (sid, after_id))
            rows = await cur.fetchall()
        return [{"id": r[0], "role": r[1], "content": r[2], "modality": r[3], "interrupted": r[4], "turn_id": r[5],
                 "created_at": r[6].isoformat()} for r in rows]

    async def merge_state(self, sid: str, patch: dict):
        """Atomic partial update (jsonb ||) so concurrent writers (turn finalize vs summarizer) never clobber each other."""
        async with self.pool.connection() as c:
            await c.execute("UPDATE sessions SET state = state || %s WHERE id=%s", (Jsonb(patch), sid))

    async def save_turn(self, t: dict):
        async with self.pool.connection() as c:
            await c.execute(
                "INSERT INTO turns (id,session_id,status,outcome,model_used,ttft_ms,total_ms,input_tokens,output_tokens,"
                "est_cost_usd,trace) VALUES (%(id)s,%(session_id)s,%(status)s,%(outcome)s,%(model)s,%(ttft_ms)s,%(total_ms)s,"
                "%(tokens_in)s,%(tokens_out)s,%(cost)s,%(trace)s)",
                {**t, "trace": Jsonb(json.loads(json.dumps(t["trace"], default=str)))})

    async def get_turn(self, tid: str) -> dict | None:
        async with self.pool.connection() as c:
            cur = await c.execute("SELECT session_id::text,status,outcome,model_used,ttft_ms,total_ms,input_tokens,"
                                  "output_tokens,est_cost_usd,trace FROM turns WHERE id=%s", (tid,))
            r = await cur.fetchone()
        if not r:
            return None
        return {"id": tid, "session_id": r[0], "status": r[1], "outcome": r[2], "model": r[3], "ttft_ms": r[4],
                "total_ms": r[5], "tokens_in": r[6], "tokens_out": r[7],
                "est_cost_usd": float(r[8]) if r[8] is not None else None, "trace": r[9]}

    async def list_turns(self, sid: str) -> list[dict]:
        async with self.pool.connection() as c:
            cur = await c.execute("SELECT id::text,status,outcome,model_used,total_ms,input_tokens,output_tokens,est_cost_usd "
                                  "FROM turns WHERE session_id=%s ORDER BY created_at", (sid,))
            return [{"id": r[0], "status": r[1], "outcome": r[2], "model": r[3], "total_ms": r[4], "tokens_in": r[5],
                     "tokens_out": r[6], "est_cost_usd": float(r[7]) if r[7] is not None else None}
                    for r in await cur.fetchall()]


class PGActionStore:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def record(self, key: str, user_id: str, action: str, result: dict) -> tuple[dict, bool]:
        async with self.pool.connection() as c:
            cur = await c.execute(
                "INSERT INTO actions (idempotency_key,user_id,action,result) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (idempotency_key) DO NOTHING RETURNING id", (key, user_id, action, Jsonb(result)))
            if await cur.fetchone():
                return result, False
            cur = await c.execute("SELECT result FROM actions WHERE idempotency_key=%s", (key,))
            return (await cur.fetchone())[0], True


class PGTicketStore:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def create(self, session_id: str, reason: str, summary: str) -> str:
        async with self.pool.connection() as c:
            cur = await c.execute("SELECT nextval('ticket_seq')")
            tid = f"TCK-{(await cur.fetchone())[0]}"
            await c.execute("INSERT INTO tickets (id,session_id,reason,summary) VALUES (%s,%s,%s,%s)",
                            (tid, session_id, reason, summary))
        return tid

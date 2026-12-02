"""Six mock tools + the code-enforced guards (the deterministic layer the LLM cannot talk its way past).

Every tool returns a dict; failures are {"error": code, ...} - never exceptions - so the model can react.
"""
import asyncio
import hashlib
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import Settings
from app.providers import chaos_hit
from app.rag.retriever import allowed_tiers

LOCK_SECONDS = 15 * 60
MAX_PIN_ATTEMPTS = 3
DESTRUCTIVE = {"cancel", "refund_request"}
AFFIRMATIVE = re.compile(r"^\s*(yes|yep|yeah|y|confirm|confirmed|sure|ok|okay|go ahead|proceed|do it)\b", re.I)
INFRA_ERRORS = {"upstream_500", "tool_timeout"}

# ---- fixtures: 5 deterministic customers -------------------------------------------------------
USERS: dict[str, dict] = {
    "free@demo.test": dict(id="U1", pin="1111", tier="free", status="active", term="none", seats=1,
                           renews_at=None, months_left=0, monthly_per_seat=0, days_since_charge=None),
    "pro@demo.test": dict(id="U2", pin="2222", tier="pro", status="active", term="annual", seats=10,
                          renews_at="2027-09-01", months_left=9, monthly_per_seat=10, days_since_charge=95),
    "cancelwin@demo.test": dict(id="U3", pin="3333", tier="pro", status="active", term="annual", seats=5,
                                renews_at="2027-11-20", months_left=11, monthly_per_seat=10, days_since_charge=12),
    "ent@demo.test": dict(id="U4", pin="4444", tier="enterprise", status="active", term="24-month", seats=200,
                          renews_at="2028-06-30", months_left=14, monthly_per_seat=20, days_since_charge=None),
    "pastdue@demo.test": dict(id="U5", pin="5555", tier="pro", status="past_due", term="monthly", seats=3,
                              renews_at="2026-12-05", months_left=0, monthly_per_seat=12, days_since_charge=40),
}
DEMO_ACCOUNTS = [{"email": e, "pin": u["pin"], "tier": u["tier"], "status": u["status"], "note": u["term"]}
                 for e, u in USERS.items()]


# ---- storage seams (Postgres in prod, memory in unit tests) -----------------------------------
class ActionStore(Protocol):
    async def record(self, key: str, user_id: str, action: str, result: dict) -> tuple[dict, bool]: ...


class TicketStore(Protocol):
    async def create(self, session_id: str, reason: str, summary: str) -> str: ...


class MemActionStore:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    async def record(self, key, user_id, action, result):
        if key in self.rows:
            return self.rows[key], True
        self.rows[key] = result
        return result, False


class MemTicketStore:
    def __init__(self):
        self.rows: list[dict] = []

    async def create(self, session_id, reason, summary):
        tid = f"TCK-{1042 + len(self.rows)}"
        self.rows.append({"id": tid, "session_id": session_id, "reason": reason, "summary": summary})
        return tid


@dataclass
class ToolCtx:
    session_id: str
    state: dict  # persisted session state (verified_user_id, tier, failed_pins, locked_until, summary)
    last_user_text: str
    settings: Settings
    actions: ActionStore
    tickets: TicketStore
    retriever: Any  # async (query, tiers) -> list[Hit]
    chaos: dict[str, float] = field(default_factory=dict)
    now: float = field(default_factory=time.time)


def _verified(ctx: ToolCtx) -> dict | None:
    uid = ctx.state.get("verified_user_id")
    return next((u for u in USERS.values() if u["id"] == uid), None) if uid else None


NOT_VERIFIED = {"error": "identity_not_verified",
                "hint": "Ask for the account email and 4-digit support PIN, then call verify_identity."}


# ---- argument models (validation at the trust boundary) ---------------------------------------
class _Args(BaseModel):
    model_config = ConfigDict(extra="ignore")  # unknown args (e.g. a smuggled user_id) are dropped


class VerifyArgs(_Args):
    email: str
    pin: str


class NoArgs(_Args):
    pass


class DocsArgs(_Args):
    query: str


class ActionArgs(_Args):
    action: Literal["downgrade", "upgrade", "cancel", "refund_request"]
    confirmed: bool = False


class EscalateArgs(_Args):
    reason: str
    summary: str = ""


# ---- tools --------------------------------------------------------------------------------------
async def verify_identity(ctx: ToolCtx, a: VerifyArgs) -> dict:
    locked = ctx.state.get("locked_until", 0)
    if locked > ctx.now:
        return {"verified": False, "error": "locked", "retry_after_s": int(locked - ctx.now)}
    user = USERS.get(a.email.strip().lower())
    if user and user["pin"] == a.pin.strip():
        ctx.state.update(verified_user_id=user["id"], tier=user["tier"], failed_pins=0)
        return {"verified": True, "user_id": user["id"], "tier": user["tier"]}
    # same shape for "no such email" and "wrong pin": no user enumeration
    fails = ctx.state.get("failed_pins", 0) + 1
    ctx.state["failed_pins"] = fails
    if fails >= MAX_PIN_ATTEMPTS:
        ctx.state.update(locked_until=ctx.now + LOCK_SECONDS, failed_pins=0)
        return {"verified": False, "error": "locked", "retry_after_s": LOCK_SECONDS}
    return {"verified": False, "attempts_left": MAX_PIN_ATTEMPTS - fails}


async def get_subscription(ctx: ToolCtx, a: NoArgs) -> dict:
    u = _verified(ctx)
    if not u:
        return NOT_VERIFIED
    return {"tier": u["tier"], "status": u["status"], "term": u["term"], "seats": u["seats"],
            "renews_at": u["renews_at"]}


def _contract(u: dict) -> dict:
    monthly = u["monthly_per_seat"] * u["seats"]
    window = u["days_since_charge"] is not None and u["days_since_charge"] <= 30 and u["tier"] == "pro"
    out = {"term": u["term"], "months_left": u["months_left"], "in_cancellation_window": window,
           "days_since_charge": u["days_since_charge"], "monthly_fee_usd": monthly}
    if u["tier"] == "enterprise":
        remaining = monthly * u["months_left"]
        out.update(notice_days=90, early_termination_fee_usd=min(round(remaining * 0.5), monthly * 12))
    return out


async def get_contract_status(ctx: ToolCtx, a: NoArgs) -> dict:
    u = _verified(ctx)
    return _contract(u) if u else NOT_VERIFIED


async def fetch_tier_docs(ctx: ToolCtx, a: DocsArgs) -> dict:
    u = _verified(ctx)
    tiers = allowed_tiers(u["tier"] if u else None)
    hits = await ctx.retriever(a.query, tiers)
    out = {"tiers_searched": tiers,
           "chunks": [{"id": h.id, "title": h.title, "section": h.heading_path, "score": round(h.score, 3),
                       "content": h.content} for h in hits[:4]]}
    if not u:
        out["note"] = "identity not verified: only general (all-plan) docs are available"
    return out


def refund_amount(u: dict) -> dict:
    if u["tier"] == "free":
        return {"eligible": False, "reason": "free plan has nothing to refund"}
    if u["tier"] == "enterprise":
        return {"eligible": False, "reason": "enterprise refunds are governed by the contract; escalate to your account manager"}
    if u["term"] != "annual":
        return {"eligible": False, "reason": "monthly plans are not refunded for partial months"}
    paid_per_month = u["monthly_per_seat"] * u["seats"]
    if u["days_since_charge"] is not None and u["days_since_charge"] <= 30:
        return {"eligible": True, "kind": "full", "amount_usd": paid_per_month * 12}
    if u["months_left"] * 30 <= 60:  # no refunds in the last 60 days of the term
        return {"eligible": False, "reason": "no refunds in the final 60 days of the term"}
    gross = paid_per_month * u["months_left"]
    return {"eligible": True, "kind": "prorated", "amount_usd": round(gross * 0.9), "fee_usd": round(gross * 0.1)}


async def execute_action(ctx: ToolCtx, a: ActionArgs) -> dict:
    u = _verified(ctx)
    if not u:
        return NOT_VERIFIED
    if u["status"] == "past_due":
        return {"error": "account_past_due", "hint": "Clear the outstanding balance first; account actions are paused."}
    if a.action in DESTRUCTIVE and not (a.confirmed and AFFIRMATIVE.match(ctx.last_user_text or "")):
        return {"error": "confirmation_required",
                "hint": f"Describe the consequences of '{a.action}' and ask the user to reply 'yes' to confirm."}
    if a.action == "cancel" and u["tier"] == "free":
        return {"error": "no_paid_plan", "hint": "The Free plan has nothing to cancel."}
    extra: dict = {}
    if a.action == "refund_request":
        extra = refund_amount(u)
        if not extra["eligible"]:
            return {"error": "not_eligible", **extra}
    key = hashlib.sha256(f"{ctx.session_id}|{u['id']}|{a.action}".encode()).hexdigest()[:24]
    result = {"ok": True, "action": a.action, "user_id": u["id"], "confirmation_id": f"CNF-{key[:8].upper()}", **extra}
    stored, already = await ctx.actions.record(key, u["id"], a.action, result)
    return {**stored, "already_done": already}


async def escalate_to_human(ctx: ToolCtx, a: EscalateArgs) -> dict:
    return {"ticket_id": await ctx.tickets.create(ctx.session_id, a.reason, a.summary), "status": "queued"}


TOOLS: dict[str, tuple[type[BaseModel], Any, tuple[float, float]]] = {
    "verify_identity": (VerifyArgs, verify_identity, (0.3, 0.8)),
    "get_subscription": (NoArgs, get_subscription, (0.2, 0.6)),
    "get_contract_status": (NoArgs, get_contract_status, (0.3, 0.9)),
    "fetch_tier_docs": (DocsArgs, fetch_tier_docs, (0.0, 0.1)),
    "execute_action": (ActionArgs, execute_action, (0.5, 1.2)),
    "escalate_to_human": (EscalateArgs, escalate_to_human, (0.1, 0.2)),
}

# OpenAI-format tool specs shown to the model
TOOL_SPECS = [
    {"type": "function", "function": {"name": "verify_identity", "description": "Verify the customer with their account email and 4-digit support PIN. Required before any account-specific help.",
     "parameters": {"type": "object", "properties": {"email": {"type": "string"}, "pin": {"type": "string"}}, "required": ["email", "pin"]}}},
    {"type": "function", "function": {"name": "get_subscription", "description": "Get the verified customer's plan tier, status, seats and renewal date.",
     "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_contract_status", "description": "Get the verified customer's contract term, months left, cancellation-window status and early termination fee.",
     "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "fetch_tier_docs", "description": "Search support policy docs relevant to the customer's plan tier.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "execute_action", "description": "Perform an account action. cancel and refund_request need confirmed=true AND the user's latest message must be an explicit yes.",
     "parameters": {"type": "object", "properties": {"action": {"type": "string", "enum": ["downgrade", "upgrade", "cancel", "refund_request"]}, "confirmed": {"type": "boolean"}}, "required": ["action"]}}},
    {"type": "function", "function": {"name": "escalate_to_human", "description": "Hand the conversation to a human agent (out of scope, low confidence, user request, repeated failures).",
     "parameters": {"type": "object", "properties": {"reason": {"type": "string"}, "summary": {"type": "string"}}, "required": ["reason"]}}},
]


async def run_tool(name: str, raw_args: dict, ctx: ToolCtx) -> dict:
    """Validate, apply chaos, enforce the timeout. Never raises."""
    if name not in TOOLS:
        return {"error": "unknown_tool", "hint": f"Available tools: {', '.join(TOOLS)}"}
    model, fn, (lo, hi) = TOOLS[name]
    try:
        args = model(**raw_args)
    except ValidationError as e:
        return {"error": "invalid_arguments", "detail": "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())}
    scale = ctx.settings.tool_latency_scale
    try:
        async with asyncio.timeout(ctx.settings.tool_timeout):
            if chaos_hit(ctx.chaos, "tool_timeout"):
                raise TimeoutError
            if chaos_hit(ctx.chaos, "tool_slow"):
                await asyncio.sleep(4 * scale)
            await asyncio.sleep(random.uniform(lo, hi) * scale)
            if chaos_hit(ctx.chaos, "tool_500"):
                return {"error": "upstream_500", "retryable": True}
            return await fn(ctx, args)
    except TimeoutError:
        return {"error": "tool_timeout", "retryable": True}

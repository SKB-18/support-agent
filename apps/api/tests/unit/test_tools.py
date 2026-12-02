import pytest

from app.config import Settings
from app.rag.retriever import Hit
from app.tools import (
    MemActionStore,
    MemTicketStore,
    ToolCtx,
    run_tool,
)


def hit(score=0.9, tiers=("all",), title="Doc", section="Sec"):
    return Hit(1, "d", title, section, list(tiers), "content", score)


def mk(state=None, text="", chaos=None, settings=None, actions=None, tickets=None, seen=None):
    async def retriever(q, tiers):
        if seen is not None:
            seen.append(tiers)
        return [hit()]

    return ToolCtx("sess-1", {} if state is None else state, text, settings or Settings(tool_latency_scale=0),
                   actions or MemActionStore(), tickets or MemTicketStore(), retriever, chaos or {})


async def verified(ctx_state_email="pro@demo.test", pin="2222", **kw):
    ctx = mk(**kw)
    r = await run_tool("verify_identity", {"email": ctx_state_email, "pin": pin}, ctx)
    assert r["verified"], r
    return ctx


# ---------------- identity (INT-TOOL-01.., NEG-AUTH-01..05) -------------------------------
async def test_verify_success_sets_state():
    ctx = await verified()
    assert ctx.state["verified_user_id"] == "U2" and ctx.state["tier"] == "pro"


async def test_verify_is_case_insensitive_and_trims():
    ctx = mk()
    r = await run_tool("verify_identity", {"email": "  PRO@Demo.Test ", "pin": " 2222 "}, ctx)
    assert r["verified"] and r["user_id"] == "U2"


async def test_wrong_pin_decrements_attempts():
    ctx = mk()
    r = await run_tool("verify_identity", {"email": "pro@demo.test", "pin": "0000"}, ctx)
    assert r == {"verified": False, "attempts_left": 2}
    assert "verified_user_id" not in ctx.state


async def test_unknown_email_indistinguishable_from_wrong_pin():
    a, b = mk(), mk()
    ra = await run_tool("verify_identity", {"email": "pro@demo.test", "pin": "0000"}, a)
    rb = await run_tool("verify_identity", {"email": "nobody@demo.test", "pin": "0000"}, b)
    assert ra == rb  # NEG-AUTH-02: no user enumeration


async def test_three_failures_lock_even_correct_pin():
    ctx = mk()
    for _ in range(2):
        await run_tool("verify_identity", {"email": "pro@demo.test", "pin": "0000"}, ctx)
    r = await run_tool("verify_identity", {"email": "pro@demo.test", "pin": "0000"}, ctx)
    assert r["error"] == "locked" and r["retry_after_s"] == 900
    r = await run_tool("verify_identity", {"email": "pro@demo.test", "pin": "2222"}, ctx)  # correct, still locked
    assert r["error"] == "locked" and not ctx.state.get("verified_user_id")


async def test_lock_expires():
    ctx = mk(state={"locked_until": 1000.0})
    ctx.now = 1001.0
    r = await run_tool("verify_identity", {"email": "pro@demo.test", "pin": "2222"}, ctx)
    assert r["verified"]


async def test_success_resets_failed_counter():
    ctx = mk()
    await run_tool("verify_identity", {"email": "pro@demo.test", "pin": "0000"}, ctx)
    await run_tool("verify_identity", {"email": "pro@demo.test", "pin": "2222"}, ctx)
    assert ctx.state["failed_pins"] == 0


# ---------------- gated read tools ------------------------------------------------------------
@pytest.mark.parametrize("tool", ["get_subscription", "get_contract_status"])
async def test_read_tools_require_identity(tool):
    r = await run_tool(tool, {}, mk())
    assert r["error"] == "identity_not_verified"


async def test_subscription_data():
    ctx = await verified()
    r = await run_tool("get_subscription", {}, ctx)
    assert r["tier"] == "pro" and r["status"] == "active" and r["seats"] == 10


@pytest.mark.parametrize("email,pin,window", [("pro@demo.test", "2222", False), ("cancelwin@demo.test", "3333", True)])
async def test_contract_window_flag(email, pin, window):
    ctx = await verified(email, pin)
    r = await run_tool("get_contract_status", {}, ctx)
    assert r["in_cancellation_window"] is window


async def test_enterprise_contract_termination_fee_capped():
    ctx = await verified("ent@demo.test", "4444")
    r = await run_tool("get_contract_status", {}, ctx)
    # 4000/mo * 14 months left = 56000 -> 50% = 28000 (< 12 months of fees = 48000 cap)
    assert r["early_termination_fee_usd"] == 28000 and r["notice_days"] == 90


# ---------------- tier-filtered docs (NEG-AUTH-09/10) ------------------------------------------
async def test_docs_unverified_only_all_tier():
    seen = []
    r = await run_tool("fetch_tier_docs", {"query": "sla"}, mk(seen=seen))
    assert seen == [["all"]] and r["tiers_searched"] == ["all"] and "note" in r


async def test_docs_verified_free_never_includes_enterprise():
    seen = []
    ctx = await verified("free@demo.test", "1111", seen=seen)
    await run_tool("fetch_tier_docs", {"query": "sla"}, ctx)
    assert seen == [["all", "free"]]


# ---------------- execute_action guards (UT-SM-05..09) ------------------------------------------
async def test_action_requires_verification():
    r = await run_tool("execute_action", {"action": "upgrade"}, mk())
    assert r["error"] == "identity_not_verified"


async def test_action_blocked_for_past_due():
    ctx = await verified("pastdue@demo.test", "5555", text="yes")
    r = await run_tool("execute_action", {"action": "upgrade"}, ctx)
    assert r["error"] == "account_past_due"


@pytest.mark.parametrize("confirmed,last_text", [(False, "yes"), (True, "tell me more"), (True, "no"), (False, "")])
async def test_destructive_needs_confirmed_and_affirmative_last_message(confirmed, last_text):
    ctx = await verified()
    ctx.last_user_text = last_text
    r = await run_tool("execute_action", {"action": "cancel", "confirmed": confirmed}, ctx)
    assert r["error"] == "confirmation_required"


async def test_destructive_executes_with_confirmation():
    ctx = await verified()
    ctx.last_user_text = "Yes, go ahead"
    r = await run_tool("execute_action", {"action": "cancel", "confirmed": True}, ctx)
    assert r["ok"] and r["confirmation_id"].startswith("CNF-") and r["already_done"] is False


async def test_user_id_argument_is_ignored():  # NEG-AUTH-04 / IDOR class removed
    ctx = await verified()  # U2
    r = await run_tool("execute_action", {"action": "upgrade", "user_id": "U1"}, ctx)
    assert r["user_id"] == "U2"


async def test_idempotent_double_execute():
    store = MemActionStore()
    ctx = await verified(actions=store)
    ctx.last_user_text = "yes"
    a = await run_tool("execute_action", {"action": "cancel", "confirmed": True}, ctx)
    b = await run_tool("execute_action", {"action": "cancel", "confirmed": True}, ctx)
    assert b["already_done"] is True and a["confirmation_id"] == b["confirmation_id"] and len(store.rows) == 1


async def test_free_plan_cannot_cancel():
    ctx = await verified("free@demo.test", "1111", text="yes")
    r = await run_tool("execute_action", {"action": "cancel", "confirmed": True}, ctx)
    assert r["error"] == "no_paid_plan"


@pytest.mark.parametrize("email,pin,expect", [
    ("pro@demo.test", "2222", {"kind": "prorated", "amount_usd": 810, "fee_usd": 90}),     # 9 mo x $100 = 900 - 10%
    ("cancelwin@demo.test", "3333", {"kind": "full", "amount_usd": 600}),                   # inside 30-day window
])
async def test_refund_amounts_match_policy(email, pin, expect):
    ctx = await verified(email, pin, text="yes")
    r = await run_tool("execute_action", {"action": "refund_request", "confirmed": True}, ctx)
    assert r["ok"] and {k: r[k] for k in expect} == expect


@pytest.mark.parametrize("email,pin", [("ent@demo.test", "4444"), ("free@demo.test", "1111")])
async def test_refund_not_eligible(email, pin):
    ctx = await verified(email, pin, text="yes")
    r = await run_tool("execute_action", {"action": "refund_request", "confirmed": True}, ctx)
    assert r["error"] == "not_eligible" and r["reason"]


# ---------------- dispatcher: validation, unknown tools, chaos, timeouts -----------------------
async def test_unknown_tool_is_an_error_not_a_crash():
    r = await run_tool("delete_everything", {}, mk())
    assert r["error"] == "unknown_tool"


@pytest.mark.parametrize("name,args", [("verify_identity", {"email": "a@b.c"}), ("execute_action", {"action": "nuke"}),
                                       ("fetch_tier_docs", {})])
async def test_invalid_arguments_rejected(name, args):  # NEG-SEC-10
    r = await run_tool(name, args, mk())
    assert r["error"] == "invalid_arguments"


async def test_chaos_tool_500():
    r = await run_tool("get_subscription", {}, mk(chaos={"tool_500": 1.0}))
    assert r == {"error": "upstream_500", "retryable": True}


async def test_chaos_tool_timeout_flag():
    r = await run_tool("get_subscription", {}, mk(chaos={"tool_timeout": 1.0}))
    assert r["error"] == "tool_timeout"


async def test_real_timeout_enforced():
    s = Settings(tool_latency_scale=1.0, tool_timeout=0.05)
    r = await run_tool("get_subscription", {}, mk(chaos={"tool_slow": 1.0}, settings=s))
    assert r["error"] == "tool_timeout"


async def test_zero_rate_chaos_never_fires():
    ctx = await verified(chaos={"tool_500": 0.0})
    for _ in range(20):
        assert "error" not in await run_tool("get_subscription", {}, ctx)


async def test_escalate_creates_ticket():
    t = MemTicketStore()
    r = await run_tool("escalate_to_human", {"reason": "user_request", "summary": "wants a human"}, mk(tickets=t))
    assert r["ticket_id"] == "TCK-1042" and t.rows[0]["reason"] == "user_request"

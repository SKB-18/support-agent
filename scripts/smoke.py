"""Post-deploy smoke test: python scripts/smoke.py https://your-api.example [--chat]
Checks health, readiness, meta, session creation, auth enforcement, security headers; --chat also streams one real turn."""
import sys

import httpx

base = sys.argv[1].rstrip("/")
chat = "--chat" in sys.argv
fails = []


def check(name, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  {extra}" if extra and not ok else ""))
    if not ok:
        fails.append(name)


with httpx.Client(base_url=base, timeout=90) as c:
    r = c.get("/healthz")
    check("healthz", r.status_code == 200, r.text)
    check("security headers", r.headers.get("x-content-type-options") == "nosniff")
    r = c.get("/readyz")
    check("readyz (db)", r.status_code == 200, r.text)
    r = c.get("/v1/meta")
    check("meta lists demo accounts", r.status_code == 200 and len(r.json().get("demo_accounts", [])) >= 3)
    check("unauthenticated history is rejected", c.get("/v1/sessions/x/messages").status_code in (401, 403, 404, 422))
    j = c.post("/v1/sessions").json()
    h = {"Authorization": f"Bearer {j['token']}"}
    check("session created", "session_id" in j)
    check("another session's token is rejected", c.get("/v1/sessions/00000000-0000-0000-0000-000000000000/messages", headers=h).status_code == 403)
    if chat:
        body, turn = "", None
        with c.stream("POST", "/v1/chat/stream", json={"session_id": j["session_id"], "message": "What happens if my payment fails?"}, headers=h) as s:
            check("chat stream opens", s.status_code == 200, str(s.status_code))
            body = "".join(s.iter_text())
        check("chat stream ends with done", "event: done" in body)
        check("answer has tokens", "event: token" in body)
        check("sources retrieved", "event: sources" in body, body[:200])
sys.exit(1 if fails else 0)

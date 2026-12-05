# Loopwise Support Agent
n[![CI](https://github.com/SKB-18/support-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/SKB-18/support-agent/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![version](https://img.shields.io/badge/version-0.1.0-informational)

A customer-support AI agent with **streaming chat and live voice on one agent core**, retrieval-grounded answers with a fact-checker, a multi-step tool loop with live progress, an observability drawer, and deliberate failure handling. Everything runs on free tiers.

> Demo: _add live URL_ · Loom: _add link_ · The demo uses fake customers; sign-in details are in the left rail.

<p align="center"><img src="docs/img/tools.png" width="49%" alt="Multi-step tool loop with live tool cards"> <img src="docs/img/drawer.png" width="49%" alt="Observability drawer"></p>
<p align="center"><img src="docs/img/voice.png" width="49%" alt="Voice mode with waveform and karaoke transcript"> <img src="docs/img/dark.png" width="49%" alt="Dark theme"></p>

## What it does (mapped to the brief)

| Requirement | Where it lives |
|---|---|
| Dual interface: chat + voice, waveform, live transcripts, interruption | `apps/web` chat UI; `WS /v1/voice` + `VoicePanel` (VAD, barge-in, tap-to-interrupt, karaoke transcript) |
| Observability drawer: traces, latency, tokens, cost | 6-tab drawer (timeline waterfall, prompts, retrieval, metrics, guardrails, live service stats), fed by the per-turn trace and `GET /v1/stats` |
| RAG over policies, confidence gating, escalation | pgvector + `bge-small`; gate on top-1 cosine (τ=0.58, calibrated in `evals/REPORT.md`); handoff creates a ticket |
| Multi-step tool loop, ≥3 tools, live progress | 6 mock tools (identity, subscription, contract, tier docs, simulated action, handoff); each step streams as a tool card |
| Resilience: LLM timeouts, rate limits, tool failures | provider ladder with jittered backoff, cooldowns, mid-stream failure handling; tool retry then graceful handoff; the **Chaos** menu lets you trigger each failure live |
| Session memory shared by chat and voice | one session store; voice turns appear in the same transcript and share verified identity; long sessions are summarized in the background |

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    C[Chat UI] -->|SSE| API
    V[Voice: mic → VAD → utterance] -->|WebSocket| API
    TTS[Browser TTS + karaoke] 
  end
  API[FastAPI] --> TM[TurnManager<br/>1 active turn/session, resumable event log]
  TM --> AG[Agent core<br/>retrieve → gate → LLM↔tools → verify → answer / escalate]
  AG --> RAG[(Postgres + pgvector)]
  AG --> LLM[Provider ladder<br/>Groq 70b → Gemini → Groq 8b]
  AG --> T[Tools + code-enforced guards]
  V -. STT .-> W[Groq Whisper]
```

Key decisions:

- **One agent core, two transports.** `run_turn()` emits typed events; SSE (chat) and WebSocket (voice) are thin adapters. Voice runs in *buffer mode*: the draft is held until the verifier passes, so an unverified claim is never spoken.
- **Guards are code, not prompts.** Identity gating, PIN lockout (3 fails / 15 min, no user enumeration), tools ignore any `user_id` the model supplies, destructive actions need `confirmed=true` *and* an affirmative last user message, idempotency keys, loop detection, iteration cap, escalation after repeated infrastructure failures.
- **Two grounding layers.** (1) retrieval gate on top-1 score; (2) a claim-level verifier over retrieved chunks and tool results. Ungrounded → the draft is retracted, regenerated once, else escalated. Verifier outage → answer kept and flagged *Unverified*; unparseable verifier output → fails closed to a human.
- **Honest limits.** The gate cannot catch “plausible but wrong company” questions (91.7% of adversarial ones pass it); the verifier and code guards carry those. See `evals/REPORT.md`.

## Run locally

```bash
cp .env.example .env              # add GROQ_API_KEY (+ GEMINI_API_KEY), SESSION_SECRET
docker compose up -d db
cd apps/api && python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
python -m app.rag.ingest && python -m app.serve                # API on :8787
cd ../web && npm ci && npm run dev -- -p 3100                  # UI on :3100
```

No API keys? Run the **mock LLM** and the whole app works offline (this is what CI and the load tests use):

```bash
python -m uvicorn tools.mock_llm.server:app --port 9000
LLM_BASE_URL_OVERRIDE=http://localhost:9000/v1 python -m app.serve   # in apps/api
```

## Tests

Run in this order; CI runs all three jobs on every PR (Postgres+pgvector service container).

| Layer | Command | Count |
|---|---|---|
| Unit + integration + negative + fuzz (Schemathesis/Hypothesis) + load + 20 s soak (API) | `cd apps/api && pytest` | 270 (97% line coverage) |
| Web unit/component | `cd apps/web && npm test` | 115 |
| End-to-end (Playwright incl. axe a11y, outage drills, fake-mic voice) | `cd apps/web && npx playwright test` | 53 |
| Gate calibration / retrieval eval | `python evals/run_eval.py` | 73 golden questions |
| Manual load | `locust -f loadtest/locustfile.py --host http://localhost:8787 -u 50 -r 5 -t 2m --headless` | – |
| Post-deploy smoke | `python scripts/smoke.py <api-url> --chat` | 8 checks |

Highlights: prompt-injection and cross-session isolation tests, PIN lockout, forged/expired tokens, WebSocket origin check, LLM 429/timeout/mid-stream drops, tool 500/timeout, verifier down/garbage, STT outage, mass client disconnects, a 60-way concurrent burst on one server (p95 ≈ 9 s on a laptop with an on-CPU embedding model; every turn completes and sessions stay isolated).

Keyboard: **Ctrl/⌘ K** opens a command palette (new chat, voice/chat, drawer, theme, one-click scenarios).

Docs: [deploy runbook](docs/DEPLOY.md) · [Loom script](docs/LOOM.md) · [submission email](docs/SUBMISSION.md).

## Abuse protection (public free-tier demo)

Per-IP sliding-window limits on chat, voice utterances and session creation (`429` + `Retry-After`), a global daily turn budget, 64 KB body limit, CORS allow-list, security headers, request IDs with one JSON access-log line per request (never message content), HMAC session tokens in an `Authorization` header (no cookies → no CSRF), `X-Forwarded-For` honoured only when `TRUST_PROXY=1`.

## Deploy (all free)

1. **Database** – Neon free Postgres; `CREATE EXTENSION vector` (the API creates the schema on boot).
2. **API** – Hugging Face Space (Docker SDK) built from `apps/api/Dockerfile` (`docker build -f apps/api/Dockerfile .` from the repo root). Secrets: `DATABASE_URL`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `SESSION_SECRET`, `ALLOWED_ORIGINS=<vercel url>`, `CHAOS_ENABLED=true`. The image bakes in the embedding model and ingests the policies on start.
3. **Web** – Vercel, root `apps/web`, env `NEXT_PUBLIC_API_URL=<space url>`. The UI shows a “waking up” state while a sleeping Space boots.
4. `python scripts/smoke.py <api-url> --chat`.

## Trade-offs

- Browser `SpeechSynthesis` for TTS and an energy VAD instead of Piper/Silero: zero extra services and runs on any free host; voice quality depends on the browser. The recorder starts at speech onset, so the first ~100 ms can clip.
- Event log and rate limiter are in-process (single instance); Redis is the upgrade if the API scales out.
- Costs are *estimated at list price*; actual spend on the free tiers is $0.

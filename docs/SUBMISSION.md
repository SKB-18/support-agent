Subject: AI Engineer take-home — Customer Support AI Agent (Kaushik)

Hi <name>,

Here is my submission.

- Live demo: <vercel url>
- Repo: <github url> (README covers architecture, tests, trade-offs; `.env.example` included)
- Loom (≈6.5 min): <loom url>

Highlights: one agent core behind SSE chat and WebSocket voice with shared session memory; RAG with a calibrated confidence gate plus a claim-level fact-checker; a multi-step tool loop with code-enforced guards and live progress; provider fallback ladder with chaos controls so you can trigger each failure; an observability drawer (waterfall, prompts, retrieval, cost); CI with 400+ tests (unit, integration, fuzz, load, E2E, accessibility).

The demo runs on free tiers and may take ~30 s to wake. Use the demo accounts in the left rail.

Thanks,
Kaushik

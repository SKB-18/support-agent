# Changelog

Format: [Keep a Changelog](https://keepachangelog.com), versioning: [SemVer](https://semver.org).

## [0.1.0] - 2026-12-03
First complete release (PRs #1-#9).

### Added
- Agent core: retrieve, confidence gate, LLM/tool loop, claim-level verifier, escalation.
- RAG over support policies (pgvector, fastembed), calibrated gate, 73-question golden set.
- Streaming chat (SSE) and live voice (WebSocket) sharing one session memory.
- Web UI: reasoning timeline, tool cards, observability drawer (traces, latency, tokens, cost, system stats), command palette, light/dark.
- Resilience: provider fallback ladder, retries, chaos modes, PIN lockout, loop caps.
- Abuse protection: rate limits, daily budget, signed session tokens, security headers.
- Operability: request IDs, JSON access log, `/v1/stats`, Docker image, deploy workflows.
- Tests: unit, integration, fuzz (Schemathesis/Hypothesis), load and soak, Playwright E2E incl. axe and mobile voice.

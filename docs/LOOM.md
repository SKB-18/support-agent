# Loom script (target 6:30)

Setup: deployed URL open, drawer closed, Chaos menu visible, a terminal with `pytest` output ready. Speak to the reviewer: *“here is how I'd want to be able to trust this in production.”*

| Time | Show | Say |
|---|---|---|
| 0:00–0:30 | App empty state | One agent core, two transports (chat via SSE, voice via WebSocket). Free tiers only. Everything I show is also covered by tests. |
| 0:30–1:45 | Scenario “Cancel & get a refund” | Multi-step tool loop streams live: verify identity → subscription → contract → confirm → action. Point at tool cards and the reasoning timeline. Guards are code: PIN lockout, identity gating, confirmation required. |
| 1:45–2:45 | “Failed payment policy” | RAG with citations; hover the source chip. Verifier badge “Grounded 0.91”. Two layers: retrieval gate, then claim-level verifier over the sources. |
| 2:45–3:30 | Off-topic + “Talk to a human” | Low confidence escalates with a ticket; τ was calibrated on 73 golden questions (REPORT.md), with honest limits on adversarial ones. |
| 3:30–4:30 | Open the drawer | Waterfall, exact prompts, retrieval scores vs τ, tokens/cost (est. at list price), guardrail verdicts per claim. |
| 4:30–5:30 | Voice | Speak a question; waveform, live transcript, karaoke answer. Interrupt mid-answer by talking. Say “my email is pro@demo.test, PIN 2222”, switch to Chat: identity chip is verified — shared memory. Drafts are verified *before* they're spoken. |
| 5:30–6:15 | Chaos menu | Turn on LLM 429 → fallback note; tool 500 → retries then graceful handoff. Mention provider ladder, cooldowns, mid-stream failure handling. |
| 6:15–6:45 | Terminal / GitHub | 253 API + 109 unit + 48 E2E tests, CI green, fuzzing, load burst, abuse limits. Trade-offs: browser TTS, in-process limiter → Redis if scaled. |

Rehearse once with a stopwatch; if over 8:00 cut the off-topic segment. Re-record rather than edit.

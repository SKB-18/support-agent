"""In-process service stats for /v1/stats (no PII). ponytail: per-instance, resets on restart; export to Prometheus if you outgrow it."""
import time
from collections import Counter, deque


def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(p * len(s)))], 1)


class Stats:
    def __init__(self, window: int = 500):
        self.started = time.time()
        self.turns = 0
        self.status: Counter[str] = Counter()
        self.outcome: Counter[str] = Counter()
        self.fallback_turns = 0
        self.degraded_turns = 0
        self.tokens_in = self.tokens_out = 0
        self.cost = 0.0
        self.lat: deque[float] = deque(maxlen=window)
        self.ttft: deque[float] = deque(maxlen=window)

    def record(self, status: str, outcome: str | None, total_ms: float, ttft_ms: float | None,
               tin: int, tout: int, cost: float | None, fell_back: bool, degraded: bool):
        self.turns += 1
        self.status[status] += 1
        self.outcome[outcome or "unknown"] += 1
        self.fallback_turns += fell_back
        self.degraded_turns += degraded
        self.tokens_in += tin or 0
        self.tokens_out += tout or 0
        self.cost += cost or 0.0
        self.lat.append(total_ms)
        if ttft_ms:
            self.ttft.append(ttft_ms)

    def snapshot(self, budget_used: int, budget_total: int) -> dict:
        lat, ttft = list(self.lat), list(self.ttft)
        return {
            "uptime_s": int(time.time() - self.started), "turns": self.turns, "by_status": dict(self.status),
            "by_outcome": dict(self.outcome), "fallback_turns": self.fallback_turns, "degraded_turns": self.degraded_turns,
            "latency_ms": {"p50": pct(lat, 0.5), "p95": pct(lat, 0.95)}, "ttft_ms": {"p50": pct(ttft, 0.5), "p95": pct(ttft, 0.95)},
            "tokens_in": self.tokens_in, "tokens_out": self.tokens_out, "est_cost_usd": round(self.cost, 5),
            "daily_budget": {"used": budget_used, "total": budget_total},
        }

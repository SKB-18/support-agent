"""Abuse protection for a public free-tier demo: per-IP sliding windows + a global daily turn budget."""
import time
from collections import defaultdict, deque


class Limiter:
    """Sliding window per key. ponytail: in-process (single instance); move to Redis if the API ever scales out."""

    def __init__(self, clock=time.monotonic):
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.clock = clock

    def check(self, key: str, limit: int, window_s: float = 60.0) -> float:
        """0.0 if allowed (and counted), else seconds until a slot frees up. limit<=0 disables."""
        if limit <= 0:
            return 0.0
        now, q = self.clock(), self.hits[key]
        while q and now - q[0] >= window_s:
            q.popleft()
        if len(q) >= limit:
            return max(window_s - (now - q[0]), 1.0)
        q.append(now)
        if len(self.hits) > 10_000:  # bound memory against IP-rotation floods
            for k in [k for k, v in self.hits.items() if not v or now - v[-1] >= window_s]:
                del self.hits[k]
        return 0.0


class Budget:
    """Global cap on LLM-backed turns per UTC day so a viral link can't burn the free-tier quota."""

    def __init__(self, daily: int, today=lambda: time.gmtime().tm_yday):
        self.daily, self.today, self.day, self.used = daily, today, today(), 0

    def take(self) -> bool:
        if self.today() != self.day:
            self.day, self.used = self.today(), 0
        if self.daily > 0 and self.used >= self.daily:
            return False
        self.used += 1
        return True

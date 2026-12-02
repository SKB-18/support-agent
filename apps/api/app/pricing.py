"""List-price estimates, USD per 1M tokens (input, output). Actual spend on free tiers is $0.

⚠verify: prices are placeholders to keep the cost metric meaningful; update from provider pages.
"""
PRICES: dict[str, tuple[float, float]] = {
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "gemini-2.0-flash": (0.10, 0.40),
    "mock-primary": (0.59, 0.79),
    "mock-fallback": (0.05, 0.08),
}


def est_cost(model: str, tokens_in: int, tokens_out: int) -> float | None:
    """None (shown as 'n/a') for unknown models rather than a wrong number."""
    p = PRICES.get(model)
    if not p:
        return None
    return round((tokens_in * p[0] + tokens_out * p[1]) / 1_000_000, 6)

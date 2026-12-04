from app.stats import Stats, pct


def test_pct_edge_cases():
    assert pct([], 0.5) is None
    assert pct([5], 0.95) == 5
    assert pct(list(range(1, 101)), 0.5) == 51 and pct(list(range(1, 101)), 0.95) == 96


def test_record_and_snapshot():
    s = Stats()
    s.record("done", "answered", 100, 20, 10, 5, 0.001, False, False)
    s.record("done", "escalated", 300, None, 4, 1, None, True, True)
    s.record("cancelled", None, 200, 30, 0, 0, 0.0, False, False)
    snap = s.snapshot(2, 10)
    assert snap["turns"] == 3 and snap["by_status"] == {"done": 2, "cancelled": 1}
    assert snap["by_outcome"] == {"answered": 1, "escalated": 1, "unknown": 1}
    assert (snap["fallback_turns"], snap["degraded_turns"]) == (1, 1)
    assert snap["latency_ms"]["p50"] == 200 and snap["tokens_in"] == 14 and snap["est_cost_usd"] == 0.001
    assert snap["ttft_ms"]["p50"] in (20, 30) and snap["daily_budget"] == {"used": 2, "total": 10}


def test_window_is_bounded():
    s = Stats(window=3)
    for i in range(10):
        s.record("done", "answered", float(i), 1, 1, 1, 0, False, False)
    assert len(s.lat) == 3 and s.turns == 10

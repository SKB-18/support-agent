from app.limits import Budget, Limiter


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_limiter_blocks_over_limit_then_frees_after_window():
    c = Clock()
    lim = Limiter(c)
    assert [lim.check("a", 3, 60) for _ in range(3)] == [0, 0, 0]
    wait = lim.check("a", 3, 60)
    assert wait == 60.0
    c.t = 59.0
    assert lim.check("a", 3, 60) == 1.0  # never reports 0 while blocked
    c.t = 60.5
    assert lim.check("a", 3, 60) == 0.0


def test_limiter_keys_are_independent_and_zero_disables():
    lim = Limiter(Clock())
    assert lim.check("a", 1) == 0 and lim.check("a", 1) > 0
    assert lim.check("b", 1) == 0
    assert all(lim.check("c", 0) == 0 for _ in range(100))


def test_limiter_memory_is_bounded_under_ip_rotation():
    c = Clock()
    lim = Limiter(c)
    for i in range(10_005):
        lim.check(f"ip{i}", 5)
    c.t = 120
    lim.check("fresh", 5)
    assert len(lim.hits) < 10_005


def test_budget_caps_and_resets_next_day():
    day = [1]
    b = Budget(2, today=lambda: day[0])
    assert [b.take() for _ in range(3)] == [True, True, False]
    day[0] = 2
    assert b.take() is True
    assert Budget(0).take() is True  # 0 = unlimited

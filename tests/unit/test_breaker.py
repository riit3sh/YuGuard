"""Circuit breaker mechanics: Wilson bounds, min_calls, trip, cooldown, half-open, refusals."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.factories import policy
from yuguard.core.breaker import (
    BreakerConfig,
    BreakerEvent,
    BreakerState,
    CallOutcome,
    CircuitBreaker,
    wilson_interval,
)

T0 = datetime(2026, 12, 7, 4, 30, tzinfo=UTC)
BAD = frozenset({"R04_GUARANTEED_RETURN"})
CFG = BreakerConfig(
    count_rules=BAD | {"R02_DISCLOSURE"},
    threshold=0.5,
    z=1.96,
    window_calls=10,
    min_calls=5,
    cooldown_minutes=10,
)


def call(
    i: int, *, bad: bool, version: str = "v1", start: datetime | None = None, minutes: float = 1.0
) -> CallOutcome:
    """Call ``i`` ends at T0 + i minutes; it lasted ``minutes`` unless ``start`` is given."""
    end = T0 + timedelta(minutes=i)
    return CallOutcome(
        call_id=f"c{i:04d}",
        agent_version=version,
        start_ts=start if start is not None else end - timedelta(minutes=minutes),
        end_ts=end,
        rule_ids=BAD if bad else frozenset(),
    )


def feed(breaker: CircuitBreaker, calls: Iterable[CallOutcome]) -> list[BreakerEvent]:
    return [e for c in calls for e in breaker.observe(c)]


# ---- Wilson interval ------------------------------------------------------------------------------
def test_wilson_known_values() -> None:
    low, high = wilson_interval(50, 100, 1.96)
    assert low == pytest.approx(0.40383, abs=1e-5)
    assert high == pytest.approx(0.59617, abs=1e-5)
    assert wilson_interval(0, 10, 1.96)[0] == 0.0
    assert wilson_interval(10, 10, 1.96)[1] == 1.0
    assert wilson_interval(0, 0, 1.96) == (0.0, 1.0)
    with pytest.raises(ValueError, match="0 <= k <= n"):
        wilson_interval(11, 10, 1.96)


@given(st.integers(1, 500).flatmap(lambda n: st.tuples(st.integers(0, n), st.just(n))))
def test_wilson_bounds_contain_the_rate(kn: tuple[int, int]) -> None:
    k, n = kn
    low, high = wilson_interval(k, n, 1.96)
    assert 0.0 <= low <= k / n <= high <= 1.0
    if k < n:  # one more success never lowers the bounds
        low2, high2 = wilson_interval(k + 1, n, 1.96)
        assert low2 >= low
        assert high2 >= high


# ---- trips --------------------------------------------------------------------------------------------
def test_no_decision_before_min_calls() -> None:
    breaker = CircuitBreaker(CFG)
    events = feed(breaker, (call(i, bad=True) for i in range(CFG.min_calls)))
    # every call violating: the lower bound clears the threshold as soon as min_calls are in
    assert [(e.to_state, e.window_calls) for e in events] == [(BreakerState.OPEN, CFG.min_calls)]
    assert events[0].call_id == f"c{CFG.min_calls - 1:04d}"
    assert events[0].wilson_low > CFG.threshold


def test_healthy_version_never_trips() -> None:
    breaker = CircuitBreaker(CFG)
    assert feed(breaker, (call(i, bad=i % 5 == 0) for i in range(500))) == []
    assert breaker.state("v1") is BreakerState.CLOSED
    stats = breaker.stats()[0]
    assert (stats.calls, stats.violating, stats.trips, stats.refused) == (500, 100, 0, 0)


def test_only_counted_rules_make_a_call_violating() -> None:
    breaker = CircuitBreaker(CFG)
    calls = [
        CallOutcome(
            call_id=f"c{i}",
            agent_version="v1",
            start_ts=T0,
            end_ts=T0 + timedelta(minutes=i),
            rule_ids=frozenset({"R01_CALLING_HOURS"}),
        )
        for i in range(50)
    ]
    assert feed(breaker, calls) == []
    assert breaker.stats()[0].violating == 0


def test_versions_are_independent() -> None:
    breaker = CircuitBreaker(CFG)
    calls = [call(i, bad=i % 2 == 0, version="bad" if i % 2 == 0 else "good") for i in range(40)]
    events = feed(breaker, calls)
    assert {e.agent_version for e in events} == {"bad"}
    assert breaker.state("good") is BreakerState.CLOSED
    assert breaker.state("never-seen") is BreakerState.CLOSED


# ---- open, cooldown, half-open ---------------------------------------------------------------------
def test_cooldown_half_open_then_close_on_healthy_calls() -> None:
    breaker = CircuitBreaker(CFG)
    events = feed(breaker, (call(i, bad=True) for i in range(5)))  # trips at c0004, T0 + 4 min
    trip_at = T0 + timedelta(minutes=4)
    assert events[-1].ts == trip_at
    # calls ending T0+5..T0+13 started (1 min earlier) while OPEN: refused
    events = feed(breaker, (call(i, bad=True) for i in range(5, 14)))
    assert events == []
    assert breaker.stats()[0].refused == 9
    assert breaker.stats()[0].refused_violating == 9
    # the first call ending at or after T0+14 (cooldown end) moves the breaker to HALF_OPEN first
    events = feed(breaker, [call(15, bad=False)])
    assert [(e.from_state, e.to_state, e.ts, e.call_id) for e in events] == [
        (BreakerState.OPEN, BreakerState.HALF_OPEN, trip_at + timedelta(minutes=10), None)
    ]
    assert events[0].window_calls == 0
    # healthy probes: once min_calls are in and the upper bound is below the threshold, CLOSED
    events = feed(breaker, (call(i, bad=False) for i in range(16, 40)))
    assert [e.to_state for e in events] == [BreakerState.CLOSED]
    assert events[0].wilson_high < CFG.threshold
    stats = breaker.stats()[0]
    assert (stats.trips, stats.first_trip_after_calls, stats.state) == (1, 5, BreakerState.CLOSED)
    assert stats.first_trip_ts == trip_at


def test_half_open_reopens_on_bad_probes() -> None:
    breaker = CircuitBreaker(CFG)
    feed(breaker, (call(i, bad=True) for i in range(5)))
    events = feed(breaker, (call(i, bad=True) for i in range(20, 25)))
    assert [e.to_state for e in events] == [BreakerState.HALF_OPEN, BreakerState.OPEN]
    assert breaker.stats()[0].trips == 2
    assert breaker.stats()[0].first_trip_after_calls == 5


def test_call_admitted_before_a_trip_is_counted_but_not_windowed() -> None:
    breaker = CircuitBreaker(CFG)
    feed(breaker, (call(i, bad=True) for i in range(5)))  # OPEN from T0 + 4 min
    long_call = call(6, bad=False, start=T0)  # started before the trip, ended during OPEN
    assert breaker.observe(long_call) == []
    stats = breaker.stats()[0]
    assert (stats.calls, stats.refused, stats.state) == (6, 0, BreakerState.OPEN)


def test_call_starting_exactly_at_the_trip_is_refused() -> None:
    breaker = CircuitBreaker(CFG)
    feed(breaker, (call(i, bad=True) for i in range(5)))
    breaker.observe(call(6, bad=False, start=T0 + timedelta(minutes=4)))
    assert breaker.stats()[0].refused == 1


def test_window_slides() -> None:
    cfg = BreakerConfig(
        count_rules=BAD, threshold=0.5, z=1.96, window_calls=10, min_calls=10, cooldown_minutes=10
    )
    breaker = CircuitBreaker(cfg)
    # 10 healthy calls fill the window; 10 bad ones push them out one by one
    events = feed(breaker, (call(i, bad=i >= 10) for i in range(20)))
    assert [e.to_state for e in events] == [BreakerState.OPEN]
    assert events[0].window_calls == 10
    assert events[0].window_violating < 10  # tripped before the window was all bad


# ---- contract -----------------------------------------------------------------------------------
def test_calls_must_arrive_in_end_time_order() -> None:
    breaker = CircuitBreaker(CFG)
    breaker.observe(call(5, bad=False))
    with pytest.raises(ValueError, match="end_ts order"):
        breaker.observe(call(4, bad=False))


def test_invalid_config_is_refused() -> None:
    bad = BreakerConfig(
        count_rules=frozenset(), threshold=2.0, z=1.96, window_calls=1, min_calls=5, cooldown_minutes=1
    )
    with pytest.raises(ValueError, match="count_rules") as info:
        CircuitBreaker(bad)
    assert "threshold" in str(info.value)
    assert "window_calls" in str(info.value)


def test_policy_breaker_config_is_usable() -> None:
    cfg = policy().breaker
    assert cfg is not None
    assert "R01_CALLING_HOURS" not in cfg.count_rules  # the dialer's fault, not the prompt's
    breaker = CircuitBreaker(cfg)
    assert feed(breaker, (call(i, bad=False) for i in range(cfg.window_calls))) == []

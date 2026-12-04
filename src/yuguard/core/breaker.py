"""Per-prompt-version circuit breaker over finished calls, in event time (pure).

Input: one ``CallOutcome`` per finished call, in non-decreasing ``end_ts`` order. The adapter
sorts the merged call summaries by ``(end_ts, call_id)``, so the breaker's output does not depend
on the shard count or on input order (I8). A call is *violating* when it has a violation of a rule
in ``count_rules``: rules about what the agent says. Calling hours are left out by the policy,
because the dialer places calls, not the prompt.

Each agent version has its own breaker:

- CLOSED: every finished call enters a sliding window of the version's last ``window_calls``
  calls. Once the window holds ``min_calls``, the breaker trips (to OPEN) when the Wilson
  lower bound of the violating-call rate exceeds ``threshold``.
- OPEN: a call of this version that *starts* now would be refused (a live guard answers
  BLOCK_CALL). After ``cooldown_minutes`` of event time it moves to HALF_OPEN with an empty
  window.
- HALF_OPEN: calls are admitted again and fill the window. Once it holds ``min_calls``, a lower
  bound above ``threshold`` re-opens the breaker and an upper bound below it closes it.

The two-sided test gives hysteresis: a version is stopped only when it is confidently worse than
the threshold, and re-admitted only when it is confidently better.

In a replay every call still happened, so the breaker also counts the calls it would have refused
and how many of them violated: the harm it would have prevented. A call that started before a
trip and finished while the breaker was OPEN is counted, but it does not move the window.
"""

from __future__ import annotations

import enum
import math
from bisect import bisect_right
from collections import deque
from datetime import datetime, timedelta

import msgspec


class BreakerState(enum.Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class BreakerConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Loaded from the policy's ``breaker`` section (no defaults in code)."""

    count_rules: frozenset[str]  # a violation of one of these makes the call violating
    threshold: float  # violating-call rate a version must stay below
    z: float  # normal quantile of the Wilson interval (1.96: 95% two-sided)
    window_calls: int  # sliding window of each version's most recent calls
    min_calls: int  # no decision on fewer calls than this
    cooldown_minutes: float  # event time spent OPEN before HALF_OPEN


class CallOutcome(msgspec.Struct, frozen=True, kw_only=True):
    """What the breaker needs to know about one finished call."""

    call_id: str
    agent_version: str
    start_ts: datetime
    end_ts: datetime
    rule_ids: frozenset[str]  # rules the guard found violated in this call


class BreakerEvent(msgspec.Struct, frozen=True, kw_only=True):
    """A state change of one version's breaker."""

    agent_version: str
    ts: datetime  # event time of the change
    from_state: BreakerState
    to_state: BreakerState
    call_id: str | None  # the call whose verdict caused it; None when a cooldown ran out
    window_calls: int
    window_violating: int
    wilson_low: float
    wilson_high: float


class VersionStats(msgspec.Struct, frozen=True, kw_only=True):
    agent_version: str
    calls: int  # finished calls of this version
    violating: int  # of them, calls with a counted violation
    refused: int  # calls that started while OPEN: a live guard would not have placed them
    refused_violating: int  # of those, violating calls: the harm the breaker would have prevented
    trips: int  # changes to OPEN
    first_trip_ts: datetime | None
    first_trip_after_calls: int | None  # admitted calls of this version up to and including the trip
    state: BreakerState  # after the version's last call


def wilson_interval(k: int, n: int, z: float) -> tuple[float, float]:
    """Wilson score interval for ``k`` successes in ``n`` trials (``(0, 1)`` when ``n == 0``)."""
    if n <= 0:
        return 0.0, 1.0
    if not 0 <= k <= n:
        msg = "need 0 <= k <= n"
        raise ValueError(msg)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n)) / denom
    # At k == 0 (k == n) the lower (upper) bound is exactly 0 (1); rounding would leave ~1e-18.
    low = 0.0 if k == 0 else max(0.0, center - half)
    high = 1.0 if k == n else min(1.0, center + half)
    return low, high


def check_config(cfg: BreakerConfig) -> list[str]:
    """Readable problems with a breaker configuration (empty when it is valid)."""
    problems: list[str] = []
    if not cfg.count_rules:
        problems.append("breaker.count_rules: must not be empty")
    if not 0.0 < cfg.threshold < 1.0:
        problems.append("breaker.threshold: must be in (0, 1)")
    if cfg.z <= 0:
        problems.append("breaker.z: must be > 0")
    if cfg.min_calls < 1:
        problems.append("breaker.min_calls: must be >= 1")
    if cfg.window_calls < cfg.min_calls:
        problems.append("breaker.window_calls: must be >= min_calls")
    if cfg.cooldown_minutes <= 0:
        problems.append("breaker.cooldown_minutes: must be > 0")
    return problems


class _VersionBreaker:
    """One version's breaker. Transitions are kept so the state at any past instant is known."""

    def __init__(self, version: str, cfg: BreakerConfig) -> None:
        self.version = version
        self.cfg = cfg
        self.state = BreakerState.CLOSED
        self.window: deque[bool] = deque(maxlen=cfg.window_calls)
        self.window_violating = 0
        self.open_until: datetime | None = None
        self.times: list[datetime] = []  # transition instants, non-decreasing
        self.states: list[BreakerState] = []  # state entered at each instant
        self.calls = 0
        self.violating = 0
        self.refused = 0
        self.refused_violating = 0
        self.admitted = 0
        self.trips = 0
        self.first_trip_ts: datetime | None = None
        self.first_trip_after_calls: int | None = None

    def state_at(self, ts: datetime) -> BreakerState:
        i = bisect_right(self.times, ts)
        return self.states[i - 1] if i else BreakerState.CLOSED

    def observe(self, call: CallOutcome, violating: bool) -> list[BreakerEvent]:
        events: list[BreakerEvent] = []
        if self.state is BreakerState.OPEN and self.open_until is not None and call.end_ts >= self.open_until:
            self.window.clear()
            self.window_violating = 0
            events.append(self._move(BreakerState.HALF_OPEN, self.open_until, None))
        self.calls += 1
        self.violating += violating
        if self.state_at(call.start_ts) is BreakerState.OPEN:
            self.refused += 1
            self.refused_violating += violating
            return events
        self.admitted += 1
        if self.state is BreakerState.OPEN:
            return events  # admitted before the trip, finished during it: counted, not windowed
        if len(self.window) == self.window.maxlen:
            self.window_violating -= self.window[0]
        self.window.append(violating)
        self.window_violating += violating
        if len(self.window) < self.cfg.min_calls:
            return events
        low, high = wilson_interval(self.window_violating, len(self.window), self.cfg.z)
        if low > self.cfg.threshold:
            self.trips += 1
            if self.first_trip_ts is None:
                self.first_trip_ts = call.end_ts
                self.first_trip_after_calls = self.admitted
            self.open_until = call.end_ts + timedelta(minutes=self.cfg.cooldown_minutes)
            events.append(self._move(BreakerState.OPEN, call.end_ts, call.call_id, (low, high)))
        elif self.state is BreakerState.HALF_OPEN and high < self.cfg.threshold:
            events.append(self._move(BreakerState.CLOSED, call.end_ts, call.call_id, (low, high)))
        return events

    def _move(
        self,
        to: BreakerState,
        ts: datetime,
        call_id: str | None,
        bounds: tuple[float, float] | None = None,
    ) -> BreakerEvent:
        n, k = len(self.window), self.window_violating
        low, high = bounds if bounds is not None else wilson_interval(k, n, self.cfg.z)
        event = BreakerEvent(
            agent_version=self.version,
            ts=ts,
            from_state=self.state,
            to_state=to,
            call_id=call_id,
            window_calls=n,
            window_violating=k,
            wilson_low=round(low, 6),
            wilson_high=round(high, 6),
        )
        self.state = to
        self.times.append(ts)
        self.states.append(to)
        return event

    def stats(self) -> VersionStats:
        return VersionStats(
            agent_version=self.version,
            calls=self.calls,
            violating=self.violating,
            refused=self.refused,
            refused_violating=self.refused_violating,
            trips=self.trips,
            first_trip_ts=self.first_trip_ts,
            first_trip_after_calls=self.first_trip_after_calls,
            state=self.state,
        )


class CircuitBreaker:
    """Breakers for every agent version seen. Feed finished calls in ``end_ts`` order."""

    def __init__(self, cfg: BreakerConfig) -> None:
        problems = check_config(cfg)
        if problems:
            raise ValueError("; ".join(problems))
        self._cfg = cfg
        self._versions: dict[str, _VersionBreaker] = {}
        self._last: datetime | None = None

    def observe(self, call: CallOutcome) -> list[BreakerEvent]:
        if self._last is not None and call.end_ts < self._last:
            msg = "calls must be observed in end_ts order"
            raise ValueError(msg)
        self._last = call.end_ts
        breaker = self._versions.get(call.agent_version)
        if breaker is None:
            breaker = self._versions[call.agent_version] = _VersionBreaker(call.agent_version, self._cfg)
        return breaker.observe(call, not call.rule_ids.isdisjoint(self._cfg.count_rules))

    def state(self, agent_version: str) -> BreakerState:
        breaker = self._versions.get(agent_version)
        return breaker.state if breaker is not None else BreakerState.CLOSED

    def stats(self) -> list[VersionStats]:
        return [self._versions[v].stats() for v in sorted(self._versions)]

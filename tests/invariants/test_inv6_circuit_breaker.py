"""I6 Circuit breaker: a faulty prompt version trips the breaker; a healthy version never does.

The dev pack (``sim/packs/dev.yaml``) makes 85% of calls with the healthy prompt version v13 and
15% with v14, whose agent-fault rates are three times higher. Every test uses the policy's own
breaker configuration (``policies/v4.yaml``, same as v2) and asserts, for each seed: v14 trips at least once,
never before ``min_calls`` of its calls; v13 never trips.

- ``test_faulty_version_trips_healthy_never_does``: 20 seeds x ``CALLS`` calls. Each call's
  outcome is the simulator's labelled rule set (a perfect detector), fed to the breaker in
  event-time order. Tests the breaker's decision rule on the simulator's version mix.
- ``test_through_the_real_pipeline``: the outcome is what the guard itself found: simulate ->
  ``audit`` with 2 worker processes -> ``summaries.jsonl`` -> breaker. One seed in the fast suite,
  all 20 seeds in the slow one (``make test-all``).

Trip latency (v14 calls up to and including the first trip) is printed per seed (``pytest -s``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.factories import policy
from yuguard.adapters.breaker_run import BREAKER_FILE
from yuguard.adapters.parallel import audit_run
from yuguard.adapters.simulate import FRAMES_FILE, simulate_to
from yuguard.core.breaker import BreakerConfig, BreakerState, CallOutcome, CircuitBreaker, VersionStats
from yuguard.sim.generator import Oracle, make_call
from yuguard.sim.pack import load_pack

SEEDS = tuple(range(1, 21))
CALLS = 2000  # about 300 v14 calls per seed
HEALTHY, FAULTY = "v13", "v14"


def _config() -> BreakerConfig:
    cfg = policy().breaker
    assert cfg is not None
    return cfg


def _labelled_outcomes(seed: int) -> list[CallOutcome]:
    pack, oracle = load_pack("dev"), Oracle(policy())
    outcomes = []
    for i in range(CALLS):
        call = make_call(pack, oracle, seed, i)
        outcomes.append(
            CallOutcome(
                call_id=call.call_id,
                agent_version=call.label.agent_version,
                start_ts=call.frames[0].ts,  # call_start
                end_ts=call.frames[-1].ts,  # call_end
                rule_ids=frozenset(e.rule_id for e in call.label.expected),
            )
        )
    outcomes.sort(key=lambda o: (o.end_ts, o.call_id))
    return outcomes


def _check(seed: int, versions: dict[str, VersionStats], cfg: BreakerConfig, how: str) -> None:
    healthy, faulty = versions[HEALTHY], versions[FAULTY]
    assert healthy.trips == 0, f"seed {seed}: healthy {HEALTHY} tripped ({how})"
    assert healthy.state is BreakerState.CLOSED
    assert healthy.refused == 0
    assert faulty.trips >= 1, f"seed {seed}: faulty {FAULTY} never tripped in {faulty.calls} calls ({how})"
    assert faulty.first_trip_after_calls is not None
    assert faulty.first_trip_after_calls >= cfg.min_calls
    print(  # trip latency, recorded for docs/invariants.md (pytest -s)
        f"I6 {how} seed {seed:2d}: {FAULTY} {faulty.calls} calls, {faulty.violating} violating, "
        f"first trip after {faulty.first_trip_after_calls}, {faulty.trips} trips, "
        f"{faulty.refused} refused; {HEALTHY} {healthy.calls} calls, {healthy.violating} violating, 0 trips"
    )


@pytest.mark.parametrize("seed", SEEDS)
def test_faulty_version_trips_healthy_never_does(seed: int) -> None:
    cfg = _config()
    breaker = CircuitBreaker(cfg)
    for outcome in _labelled_outcomes(seed):
        breaker.observe(outcome)
    _check(seed, {s.agent_version: s for s in breaker.stats()}, cfg, "labels")


def _pipeline_versions(tmp_path: Path, seed: int) -> dict[str, VersionStats]:
    sim = tmp_path / "sim"
    simulate_to(sim, "dev", seed, CALLS, policy())
    run = audit_run(sim / FRAMES_FILE, tmp_path / "audit", workers=2)
    assert run.breaker is not None
    written = json.loads((tmp_path / "audit" / BREAKER_FILE).read_text(encoding="utf-8"))
    assert [v["agent_version"] for v in written["versions"]] == [HEALTHY, FAULTY]
    return {s.agent_version: s for s in run.breaker.versions}


def test_through_the_real_pipeline(tmp_path: Path) -> None:
    _check(SEEDS[0], _pipeline_versions(tmp_path, SEEDS[0]), _config(), "pipeline")


@pytest.mark.slow
@pytest.mark.parametrize("seed", SEEDS)
def test_through_the_real_pipeline_all_seeds(tmp_path: Path, seed: int) -> None:
    _check(seed, _pipeline_versions(tmp_path, seed), _config(), "pipeline")

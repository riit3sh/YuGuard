"""The breaker adapter: summaries in event-time order in, deterministic breaker files out."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import msgspec

from tests.e2e.test_cli_audit import write_input
from yuguard.adapters.breaker_run import BREAKER_EVENTS_FILE, BREAKER_FILE, read_outcomes, run_breaker
from yuguard.adapters.parallel import audit_run
from yuguard.adapters.policy_files import default_policy_path
from yuguard.core.breaker import BreakerConfig

T0 = datetime(2026, 12, 7, 4, 30, tzinfo=UTC)
CFG = BreakerConfig(
    count_rules=frozenset({"R04_GUARANTEED_RETURN"}),
    threshold=0.5,
    z=1.96,
    window_calls=10,
    min_calls=5,
    cooldown_minutes=10,
)


def _summary(call_id: str, end_min: int, rules: list[str], version: str = "v14") -> bytes:
    end = T0 + timedelta(minutes=end_min)
    row = {
        "call_id": call_id,
        "agent_version": version,
        "start_ts": (end - timedelta(minutes=1)).isoformat(),
        "end_ts": end.isoformat(),
        "violations": [{"rule_id": r, "turn": 1, "evidence": "", "detail": ""} for r in rules],
        "anomalies": [],
    }
    return msgspec.json.encode(row) + b"\n"


def test_outcomes_are_read_in_event_time_order(tmp_path: Path) -> None:
    path = tmp_path / "summaries.jsonl"
    # sorted by call_id on disk (as the merge writes them), not by end time
    rows = [_summary("a", 5, []), _summary("b", 1, ["R04_GUARANTEED_RETURN"]), _summary("c", 1, [])]
    path.write_bytes(b"".join(rows))
    outcomes = read_outcomes(path)
    assert [o.call_id for o in outcomes] == ["b", "c", "a"]
    assert outcomes[0].rule_ids == frozenset({"R04_GUARANTEED_RETURN"})


def test_run_breaker_writes_events_and_totals(tmp_path: Path) -> None:
    path = tmp_path / "summaries.jsonl"
    path.write_bytes(b"".join(_summary(f"c{i:03d}", i, ["R04_GUARANTEED_RETURN"]) for i in range(8)))
    report = run_breaker(path, tmp_path, CFG)
    events = [json.loads(line) for line in (tmp_path / BREAKER_EVENTS_FILE).read_text().splitlines()]
    assert [(e["from_state"], e["to_state"], e["call_id"]) for e in events] == [("CLOSED", "OPEN", "c004")]
    totals = json.loads((tmp_path / BREAKER_FILE).read_text())
    assert totals["count_rules"] == ["R04_GUARANTEED_RETURN"]
    assert totals["versions"][0]["trips"] == 1
    assert totals["versions"][0]["refused"] == 3  # c005..c007 started while open
    assert report.events == 1


def test_policy_without_breaker_writes_no_breaker_files(tmp_path: Path) -> None:
    src = tmp_path / "frames.jsonl"
    write_input(src, n_calls=6)
    out = tmp_path / "out"
    with_breaker = audit_run(src, out, workers=1)
    assert with_breaker.breaker is not None
    assert (out / BREAKER_FILE).is_file()
    v1 = default_policy_path().parent / "v1.yaml"  # frozen v1 has no breaker section
    without = audit_run(src, out, workers=1, policy_path=v1)
    assert without.breaker is None
    assert not (out / BREAKER_FILE).exists()  # the previous run's files are cleared
    assert not (out / BREAKER_EVENTS_FILE).exists()

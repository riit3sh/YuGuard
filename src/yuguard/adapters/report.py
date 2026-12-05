"""Run report: ``report.json`` (deterministic: counts, metrics, no timings) and a self-contained
``report.html`` (inline CSS, no scripts, no external assets).

Everything shown comes from structured outputs: counts, rule ids, template category names and,
as examples, violation evidence, which is shielded ``RedactedText`` written by the audit log.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Final

import msgspec

from yuguard.adapters.classifier_eval import ClassifierEval
from yuguard.adapters.evaluate import EvalReport, ScoredRule
from yuguard.adapters.parallel import SUMMARIES_FILE, RunResult
from yuguard.adapters.simulate import SimResult

REPORT_JSON: Final = "report.json"
REPORT_HTML: Final = "report.html"
_EXAMPLES: Final = 14
_PER_RULE: Final = 2


class Example(msgspec.Struct, frozen=True, kw_only=True):
    call_id: str
    rule_id: str
    turn: int | None
    evidence: str  # redacted text from the audit log
    detail: str


class PackSection(msgspec.Struct, frozen=True, kw_only=True):
    pack: str
    sim: SimResult
    run: RunResult
    audit_log_problems: tuple[str, ...]
    eval: EvalReport
    examples: tuple[Example, ...]
    classifier: ClassifierEval | None = None  # the classifier on its own (when it was used)


class Report(msgspec.Struct, frozen=True, kw_only=True):
    title: str
    policy_version: str
    policy_digest: str
    git_sha: str
    packs: tuple[PackSection, ...]


class _V(msgspec.Struct):
    rule_id: str
    turn: int | None
    evidence: str
    detail: str


class _S(msgspec.Struct):
    call_id: str
    violations: list[_V]


def violation_examples(out_dir: Path, limit: int = _EXAMPLES) -> tuple[Example, ...]:
    """First violations by call id, at most two per rule, for the report."""
    decoder = msgspec.json.Decoder(_S)
    per_rule: dict[str, int] = {}
    found: list[Example] = []
    with (out_dir / SUMMARIES_FILE).open("rb") as fh:
        for line in fh:
            if not line.strip():
                continue
            summary = decoder.decode(line)
            for v in summary.violations:
                if per_rule.get(v.rule_id, 0) >= _PER_RULE:
                    continue
                per_rule[v.rule_id] = per_rule.get(v.rule_id, 0) + 1
                found.append(
                    Example(
                        call_id=summary.call_id,
                        rule_id=v.rule_id,
                        turn=v.turn,
                        evidence=v.evidence,
                        detail=v.detail,
                    )
                )
                if len(found) >= limit:
                    return tuple(sorted(found, key=lambda e: e.rule_id))
    return tuple(sorted(found, key=lambda e: e.rule_id))


def write_report(report: Report, out_dir: Path) -> None:
    (out_dir / REPORT_JSON).write_bytes(msgspec.json.format(msgspec.json.encode(report), indent=2) + b"\n")
    (out_dir / REPORT_HTML).write_text(render_html(report), encoding="utf-8", newline="\n")


# ---- HTML ------------------------------------------------------------------------------------------
_CSS: Final = """
body{font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:2rem auto;max-width:1100px;
color:#1d2330;padding:0 1rem}
h1{font-size:1.5rem;margin-bottom:.2rem}h2{font-size:1.15rem;margin-top:2rem;border-bottom:1px solid #d8dde6}
h3{font-size:1rem;margin-top:1.3rem}.muted{color:#5b6475}
table{border-collapse:collapse;margin:.5rem 0 1rem;width:100%}
th,td{border-bottom:1px solid #e4e8ef;padding:.3rem .5rem;text-align:left;vertical-align:top}
th{background:#f4f6fa;font-weight:600}td.n{text-align:right;font-variant-numeric:tabular-nums}
code{background:#f4f6fa;padding:0 .25rem;border-radius:3px}.ok{color:#11743c}.bad{color:#b3261e}
"""


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def _ci(scored: ScoredRule, metric: str) -> str:
    interval = getattr(scored.ci95, metric)
    return "" if interval is None else f"{100 * interval.low:.1f}-{100 * interval.high:.1f}"


def _rules_table(ev: EvalReport) -> str:
    rows = []
    for scored in (*ev.rules, ev.micro):
        s = scored.score
        rows.append(
            f"<tr><td><code>{_e(s.rule_id)}</code></td><td class=n>{s.support}</td><td class=n>{s.tp}</td>"
            f"<td class=n>{s.fp}</td><td class=n>{s.fn}</td><td class=n>{_pct(s.precision)}</td>"
            f"<td class=n>{_ci(scored, 'precision')}</td><td class=n>{_pct(s.recall)}</td>"
            f"<td class=n>{_ci(scored, 'recall')}</td><td class=n>{_pct(s.f1)}</td>"
            f"<td class=n>{_ci(scored, 'f1')}</td></tr>"
        )
    head = (
        "<tr><th>rule</th><th>labelled</th><th>TP</th><th>FP</th><th>FN</th><th>precision</th>"
        "<th>95% CI</th><th>recall</th><th>95% CI</th><th>F1</th><th>95% CI</th></tr>"
    )
    return f"<table>{head}{''.join(rows)}</table>"


def _counts_table(title: str, counts: dict[str, int]) -> str:
    if not counts:
        return f"<p class=muted>{_e(title)}: none</p>"
    rows = "".join(f"<tr><td><code>{_e(k)}</code></td><td class=n>{v}</td></tr>" for k, v in counts.items())
    return f"<table><tr><th>{_e(title)}</th><th>count</th></tr>{rows}</table>"


def _errors(title: str, by_rule: dict[str, dict[str, int]]) -> str:
    if not by_rule:
        return f"<p class=muted>{_e(title)}: none</p>"
    rows = "".join(
        f"<tr><td><code>{_e(rule)}</code></td><td>{_e(', '.join(f'{c} x{n}' for c, n in cats.items()))}</td>"
        "</tr>"
        for rule, cats in by_rule.items()
    )
    return f"<table><tr><th>rule</th><th>{_e(title)} (template category x count)</th></tr>{rows}</table>"


def _breaker(run: RunResult) -> str:
    b = run.breaker
    if b is None:
        return "<p class=muted>Circuit breaker: not configured in this policy.</p>"
    rows = "".join(
        f"<tr><td><code>{_e(v.agent_version)}</code></td><td class=n>{v.calls}</td>"
        f"<td class=n>{_pct(v.violating / v.calls if v.calls else None)}</td><td class=n>{v.trips}</td>"
        f"<td class=n>{_e('' if v.first_trip_after_calls is None else v.first_trip_after_calls)}</td>"
        f"<td class=n>{v.refused}</td><td class=n>{v.refused_violating}</td><td>{_e(v.state.value)}</td></tr>"
        for v in b.versions
    )
    head = (
        "<tr><th>version</th><th>calls</th><th>violating (as flagged)</th><th>trips</th>"
        "<th>first trip after calls</th><th>would refuse</th><th>of them violating</th>"
        "<th>state at end</th></tr>"
    )
    rules = ", ".join(b.count_rules)
    return f"""<h3>Circuit breaker (per agent version, in event time)</h3>
<p class=muted>Trips when the Wilson lower bound (z={b.z:g}) of the violating-call rate over a version's
last {b.window_calls} calls exceeds {100 * b.threshold:g}% (at least {b.min_calls} calls); half-open after
{b.cooldown_minutes:g} min, closed again when the upper bound is below the threshold. A call is violating
if it broke one of: {_e(rules)}. "Would refuse": calls that started while the breaker was open
({b.events} state changes in <code>breaker_events.jsonl</code>).</p>
<table>{head}{rows}</table>"""


def _classifier(ce: ClassifierEval | None) -> str:
    if ce is None:
        return "<p class=muted>Intent classifier: not used in this run.</p>"
    rows = "".join(
        f"<tr><td><code>{_e(s.intent)}</code></td><td class=n>{s.support}</td><td class=n>{s.tp}</td>"
        f"<td class=n>{s.fp}</td><td class=n>{s.fn}</td><td class=n>{_pct(s.precision)}</td>"
        f"<td class=n>{_pct(s.recall)}</td><td class=n>{_pct(s.f1)}</td></tr>"
        for s in (*ce.intents, ce.micro)
    )
    cal = ce.calibration
    bins = "".join(
        f"<tr><td class=n>{b.low:.1f}-{b.high:.1f}</td><td class=n>{b.count}</td>"
        f"<td class=n>{_pct(b.mean_probability)}</td><td class=n>{_pct(b.positive_rate)}</td></tr>"
        for b in cal.bins
        if b.count
    )
    ece = "n/a" if cal.ece is None else f"{cal.ece:.4f}"
    brier = "n/a" if cal.brier is None else f"{cal.brier:.4f}"
    title = f"Intent classifier on its own ({ce.turns} turns of {ce.calls} calls; threshold {ce.threshold:g})"
    return f"""<h3>{title}</h3>
<p class=muted>Scored as if consulted on every turn; in the guard it only fills in intents the lexicon
left undecided. Unit: {_e(ce.unit)}. Calibration over {cal.count} pairs: ECE {ece}, Brier {brier}.</p>
<table><tr><th>intent</th><th>labelled</th><th>TP</th><th>FP</th><th>FN</th><th>precision</th><th>recall</th>
<th>F1</th></tr>{rows}</table>
<table><tr><th>probability bin</th><th>pairs</th><th>mean probability</th><th>positive rate</th></tr>
{bins}</table>"""


def _section(sec: PackSection) -> str:
    run, sim, ev = sec.run, sec.sim, sec.eval
    log_state = (
        "<span class=ok>intact</span>"
        if not sec.audit_log_problems
        else f"<span class=bad>{len(sec.audit_log_problems)} problem(s)</span>"
    )
    versions = "".join(
        f"<tr><td><code>{_e(v.agent_version)}</code></td><td class=n>{v.calls}</td>"
        f"<td class=n>{_pct(v.labelled_violating / v.calls if v.calls else None)}</td>"
        f"<td class=n>{_pct(v.flagged / v.calls if v.calls else None)}</td></tr>"
        for v in ev.versions
    )
    examples = "".join(
        f"<tr><td><code>{_e(x.call_id)}</code></td><td><code>{_e(x.rule_id)}</code></td>"
        f"<td class=n>{_e('' if x.turn is None else x.turn)}</td><td>{_e(x.evidence)}</td>"
        f"<td class=muted>{_e(x.detail)}</td></tr>"
        for x in sec.examples
    )
    return f"""
<h2>Pack <code>{_e(sec.pack)}</code></h2>
<p>{sim.calls} calls (seed {sim.seed}), {sim.frames} frames delivered as {sim.lines} lines
({sim.duplicates} duplicates, {sim.malformed} malformed, up to {sim.max_in_flight} calls in flight).
Audit: {run.frames} frames, {run.duplicates} duplicates dropped, {run.quarantined} lines quarantined,
{run.audit_records} audit records, audit log {log_state}.</p>
<h3>Detection against labels (unit: {_e(ev.unit)}; 95% CI: call-level bootstrap,
{ev.bootstrap_replicates} replicates)</h3>
{_rules_table(ev)}
<h3>By agent version</h3>
<table><tr><th>version</th><th>calls</th><th>labelled violating</th><th>flagged</th></tr>{versions}</table>
<h3>Errors by template category</h3>
{_errors("missed", ev.misses_by_category)}
{_errors("false alarms", ev.false_alarms_by_category)}
<h3>What the guard did</h3>
{_counts_table("decision", run.tally.decisions)}
{_counts_table("violations by rule", run.tally.violations)}
{_counts_table("stream anomalies", run.tally.anomalies)}
{_breaker(run)}
{_classifier(sec.classifier)}
<h3>Example violations (evidence is the shielded text from the audit log)</h3>
<table><tr><th>call</th><th>rule</th><th>turn</th><th>evidence</th><th>detail</th></tr>{examples}</table>
"""


def render_html(report: Report) -> str:
    sections = "".join(_section(s) for s in report.packs)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{_e(report.title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>{_CSS}</style></head>
<body><h1>{_e(report.title)}</h1>
<p class=muted>policy <code>{_e(report.policy_version)}</code> (sha256 {_e(report.policy_digest[:16])}...),
code <code>{_e(report.git_sha[:12])}</code>. Synthetic calls; headline metrics are the held-out pack's.</p>
{sections}
</body></html>
"""

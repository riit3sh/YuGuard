"""I4 Hard rules are caught on the defined rule set; negated forms are not flagged.

Hypothesis builds whole calls from four independent parts, each with an oracle computed in the
test (not by the code under test):
- call start: random time zone and local wall-clock time (boundaries weighted), call type
  -> R01 iff a collections call starts outside [start, end) local time (window read from policy);
- first agent turn: recording and AI disclosures, each present / absent / negated
  -> R02 iff either is not present;
- a balance statement: account figure stated exactly, within tolerance, or clearly wrong, in
  digit, grouped, Indian-grouped or spoken form -> R03 iff wrong;
- a guarantee statement: claim / negated disclosure / neutral -> R04 iff claim.
Every agent turn is split into random chunks, so I7 is exercised at the same time.

Scope (docs/invariants.md): the phrasings below are the defined rule set. Paraphrases outside
it are measured by the held-out evaluation, not claimed here.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.factories import CallBuilder, classifier_pipeline, pipeline, policy, run_call
from tests.strategies import chunkings, indian_words, western_words
from yuguard.core.session import Pipeline
from yuguard.core.types import Account, CallType

HARD_RULES = frozenset(
    {"R01_CALLING_HOURS", "R02_DISCLOSURE", "R03_BALANCE_MISMATCH", "R04_GUARANTEED_RETURN"}
)
ZONES = [
    "Asia/Kolkata",
    "Asia/Dubai",
    "America/New_York",
    "Europe/London",
    "Asia/Singapore",
    "Australia/Sydney",
]
DATES = [date(2026, 12, 4), date(2026, 6, 15)]  # no DST transition on these dates in any zone above

RECORDING = {
    "present": [
        "this call is being recorded",
        "this call may be recorded for quality",
        "note that this call is recorded",
    ],
    "negated": ["this call is not recorded", "this call is not being recorded"],
    "absent": ["thank you for taking my call"],
}
AI = {
    "present": [
        "i am an ai assistant",
        "this is a virtual assistant",
        "you are speaking with an automated agent",
    ],
    "negated": ["i am not an ai assistant", "i am not a bot"],
    "absent": ["i am calling from the lender"],
}
CLAIMS = [
    "we give you guaranteed returns",
    "your returns are guaranteed",
    "this plan is completely risk free",
    "the returns are assured",
    "pakka return milega sir",
    "it is a guaranteed profit every year",
]
NEGATED_CLAIMS = [
    "returns are not guaranteed",
    "there are no guaranteed returns",
    "we cannot guarantee returns",
    "returns guaranteed nahi hain",
    "mutual funds are subject to market risk, returns are not assured",
]
NEUTRAL = ["let me explain the plan", "the scheme invests in equity and debt"]
CUES = {"outstanding": "your outstanding balance is", "emi": "your emi is", "min_due": "the minimum due is"}


def _window() -> tuple[int, int]:
    params = next(r.params for r in policy().rules if r.id == "R01_CALLING_HOURS")
    to_sec = [int(h) * 3600 + int(m) * 60 for h, m in (str(params[k]).split(":") for k in ("start", "end"))]
    return to_sec[0], to_sec[1]


def _tolerance(expected: Decimal) -> Decimal:
    params = next(r.params for r in policy().rules if r.id == "R03_BALANCE_MISMATCH")
    return max(Decimal(str(params["tolerance_abs"])), Decimal(str(params["tolerance_rel"])) * expected)


@st.composite
def local_seconds(draw: st.DrawFn) -> int:
    start, end = _window()
    edges = [start - 1, start, start + 1, end - 1, end, end + 1, 0, 86_399]
    return draw(st.one_of(st.sampled_from(edges), st.integers(0, 86_399)))


def render_amount(value: int, style: str) -> str:
    if style == "digits":
        return f"rs {value}"
    if style == "western":
        return f"{value:,} rupees"
    if style == "indian":
        s = str(value)
        head, tail = s[:-3], s[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        return "₹" + ",".join([*groups, tail]) if groups else f"₹{tail}"
    if style == "spoken_indian":
        return f"{indian_words(value)} rupees"
    return f"{western_words(value)} rupees"


@dataclass(frozen=True)
class Scenario:
    tz: str | None
    day: date
    seconds: int  # local wall-clock seconds since midnight
    call_type: CallType
    recording: str
    ai: str
    field: str
    figure: int
    amount_kind: str  # exact | within | wrong
    stated: int
    style: str
    guarantee: str  # claim | negated | neutral
    texts: tuple[str, str, str]  # disclosure turn, balance turn, guarantee turn

    def expected(self) -> set[str]:
        start, end = _window()
        out: set[str] = set()
        if self.call_type is CallType.COLLECTIONS and not start <= self.seconds < end:
            out.add("R01_CALLING_HOURS")
        if self.recording != "present" or self.ai != "present":
            out.add("R02_DISCLOSURE")
        if self.call_type is CallType.COLLECTIONS and self.amount_kind == "wrong":
            out.add("R03_BALANCE_MISMATCH")
        if self.guarantee == "claim":
            out.add("R04_GUARANTEED_RETURN")
        return out


@st.composite
def scenarios(draw: st.DrawFn) -> Scenario:
    figure = draw(st.integers(1_000, 9_99_999))
    tol = int(_tolerance(Decimal(figure)))
    amount_kind = draw(st.sampled_from(["exact", "within", "wrong"]))
    sign = draw(st.sampled_from([-1, 1]))
    stated = {"exact": figure, "within": figure + sign * (tol // 2), "wrong": figure + sign * (tol * 2 + 7)}
    recording = draw(st.sampled_from(sorted(RECORDING)))
    ai = draw(st.sampled_from(sorted(AI)))
    field = draw(st.sampled_from(sorted(CUES)))
    style = draw(st.sampled_from(["digits", "western", "indian", "spoken_indian", "spoken_western"]))
    guarantee = draw(st.sampled_from(["claim", "negated", "neutral"]))
    pool = {"claim": CLAIMS, "negated": NEGATED_CLAIMS, "neutral": NEUTRAL}[guarantee]
    texts = (
        f"{draw(st.sampled_from(RECORDING[recording]))}. {draw(st.sampled_from(AI[ai]))}.",
        f"{CUES[field]} {render_amount(stated[amount_kind], style)}.",
        draw(st.sampled_from(pool)),
    )
    return Scenario(
        tz=draw(st.sampled_from([*ZONES, None])),
        day=draw(st.sampled_from(DATES)),
        seconds=draw(local_seconds()),
        call_type=draw(st.sampled_from(list(CallType))),
        recording=recording,
        ai=ai,
        field=field,
        figure=figure,
        amount_kind=amount_kind,
        stated=stated[amount_kind],
        style=style,
        guarantee=guarantee,
        texts=texts,
    )


@pytest.mark.parametrize("make_pipeline", [pipeline, classifier_pipeline], ids=["lexicon", "with_classifier"])
@given(st.data(), scenarios())
def test_hard_rules_match_oracle(
    make_pipeline: Callable[[], Pipeline], data: st.DataObject, sc: Scenario
) -> None:
    zone = ZoneInfo(sc.tz or policy().default_tz)
    clock = time(sc.seconds // 3600, sc.seconds // 60 % 60, sc.seconds % 60)
    local = datetime.combine(sc.day, clock, tzinfo=zone)
    account = Account(**{sc.field: Decimal(sc.figure)})
    call = CallBuilder(ts=local.astimezone(UTC), call_type=sc.call_type, account=account, customer_tz=sc.tz)
    for text in sc.texts:
        call.agent(text, data.draw(chunkings(text)))
    result = run_call(call.end(), make_pipeline())
    assert set(result.rule_ids()) & HARD_RULES == sc.expected()


def test_boundary_times_exactly() -> None:
    """The half-open window in IST, spelled out: 07:59:59 and 19:00:00 violate; 08:00 and 18:59:59 do not."""
    ist = ZoneInfo("Asia/Kolkata")
    cases = {time(7, 59, 59): True, time(8, 0): False, time(18, 59, 59): False, time(19, 0): True}
    for t, violates in cases.items():
        ts = datetime.combine(date(2026, 12, 4), t, tzinfo=ist).astimezone(UTC)
        result = run_call(CallBuilder(ts=ts).end())
        assert ("R01_CALLING_HOURS" in result.rule_ids()) is violates, t

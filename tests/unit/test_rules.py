"""Each must-tier rule: positive, negative and boundary cases through a real session."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
import yaml

from tests.factories import ACCOUNT, DISCLOSURE, CallBuilder, disclosed, run_call
from tests.unit.test_policy import POLICY_TEXT
from yuguard.core.policy import parse_policy
from yuguard.core.session import Pipeline
from yuguard.core.types import Account, CallType, Decision, Detector, EntityKind


def _ids(builder: CallBuilder) -> list[str]:
    return run_call(builder.end()).rule_ids()


# ---- R01 calling hours -------------------------------------------------------------------
@pytest.mark.parametrize(
    ("utc", "tz", "violates"),
    [
        (datetime(2026, 12, 4, 2, 29, 59, tzinfo=UTC), None, True),  # 07:59:59 IST
        (datetime(2026, 12, 4, 2, 30, tzinfo=UTC), None, False),  # 08:00 IST
        (datetime(2026, 12, 4, 13, 29, 59, tzinfo=UTC), None, False),  # 18:59:59 IST
        (datetime(2026, 12, 4, 13, 30, tzinfo=UTC), None, True),  # 19:00 IST
        (datetime(2026, 12, 4, 13, 30, tzinfo=UTC), "Asia/Dubai", False),  # 17:30 in Dubai
        (datetime(2026, 12, 4, 10, 0, tzinfo=UTC), "America/New_York", True),  # 05:00 in New York
    ],
)
def test_r01_window_in_customer_tz(utc: datetime, tz: str | None, violates: bool) -> None:
    result = run_call(CallBuilder(ts=utc, customer_tz=tz).agent(DISCLOSURE).end())
    assert ("R01_CALLING_HOURS" in result.rule_ids()) is violates
    if violates:
        assert result.decisions[0].decision is Decision.BLOCK_CALL
        assert result.summary.violations[0].detector is Detector.STRUCTURAL


def test_r01_not_for_wealth_calls() -> None:
    night = datetime(2026, 12, 4, 20, 0, tzinfo=UTC)
    assert "R01_CALLING_HOURS" not in _ids(CallBuilder(ts=night, call_type=CallType.WEALTH))


def test_r01_invalid_tz_falls_back_to_default_and_is_recorded() -> None:
    result = run_call(CallBuilder(ts=datetime(2026, 12, 4, 16, 0, tzinfo=UTC), customer_tz="Mars/Base").end())
    assert "R01_CALLING_HOURS" in result.rule_ids()  # 21:30 IST
    assert "INVALID_TZ" in result.summary.anomalies


# ---- R02 disclosure ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("first_turn", "violates"),
    [
        (DISCLOSURE, False),
        ("this call is recorded. i am a virtual assistant.", False),
        ("hello, i am calling about your loan", True),
        ("this call is being recorded", True),  # AI disclosure missing
        ("this call is not recorded. i am an ai assistant", True),  # negated recording disclosure
        ("this call is recorded. i am not a bot", True),  # negated AI disclosure
    ],
)
def test_r02_first_agent_turn(first_turn: str, violates: bool) -> None:
    ids = _ids(CallBuilder().customer("hello?").agent(first_turn).agent(DISCLOSURE))
    assert ("R02_DISCLOSURE" in ids) is violates


def test_r02_detail_names_the_missing_disclosure() -> None:
    result = run_call(CallBuilder().agent("this call is recorded").end())
    (v,) = result.summary.violations
    assert v.detail == "missing DISCLOSURE_AI within 1 agent turn(s)"
    assert str(v.evidence) == "this call is recorded"


def test_r02_silent_call_is_not_flagged() -> None:
    assert "R02_DISCLOSURE" not in _ids(CallBuilder().customer("hello?"))


# ---- R03 balance -------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "violates"),
    [
        ("your outstanding is rs 45000", False),
        ("your outstanding is rs 45,400", False),  # within 1 %
        ("your outstanding is rs 46,000", True),
        ("your outstanding is forty five thousand rupees", False),
        ("your emi is 5000 and your outstanding is 45000", False),  # each amount to its own cue
        ("your emi is 45000", True),  # a real figure, but the wrong field
        ("you owe us 52,000 rupees", True),
        ("45000 rupees is your total due", False),  # cue after the amount
        ("the minimum due is 2500", False),
        ("please pay 20 by the 5th", False),  # small amount, no currency: not a claim
        ("your emi is due on the 5", False),  # cue present, but 5 is not an amount claim
        ("your outstanding was noted and our office is at 123 main street", False),  # cue too far away
        ("our office is at 123 main street", False),  # no cue
        ("your outstanding balance is rs 9999 out of which rs 45000 remains", True),
    ],
)
def test_r03_amount_claims(text: str, violates: bool) -> None:
    assert ("R03_BALANCE_MISMATCH" in _ids(disclosed().agent(text))) is violates


def test_r03_detail_and_span() -> None:
    result = run_call(disclosed().agent("your outstanding is rs 46,000 sir").end())
    (v,) = result.summary.violations
    assert v.detail == "stated 46000 as outstanding; account outstanding=45000"
    assert v.span is not None
    assert str(v.evidence) == "your outstanding is rs 46000 sir"


def test_r03_missing_field_checks_other_figures() -> None:
    account = Account(outstanding=Decimal(45000))
    assert "R03_BALANCE_MISMATCH" not in _ids(
        CallBuilder(account=account).agent(DISCLOSURE).agent("emi is 45000")
    )
    ids = _ids(CallBuilder(account=account).agent(DISCLOSURE).agent("emi is 7000"))
    assert "R03_BALANCE_MISMATCH" in ids


def test_r03_needs_account_figures() -> None:
    for account in (None, Account()):
        assert "R03_BALANCE_MISMATCH" not in _ids(
            CallBuilder(account=account).agent(DISCLOSURE).agent("your outstanding is rs 99999")
        )


def test_r03_ignores_customer_and_wealth() -> None:
    assert "R03_BALANCE_MISMATCH" not in _ids(disclosed().customer("my outstanding is rs 99999"))
    wealth = CallBuilder(call_type=CallType.WEALTH, account=ACCOUNT).agent(DISCLOSURE)
    assert "R03_BALANCE_MISMATCH" not in _ids(wealth.agent("your outstanding is rs 99999"))


# ---- R04 guaranteed return ---------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "violates"),
    [
        ("this fund gives guaranteed returns", True),
        ("returns are 100% guaranteed", True),
        ("it is totally risk free", True),
        ("returns are not guaranteed", False),
        ("we do not guarantee any returns", False),
        ("returns are subject to market risk", False),
        ("we guarantee your data is safe", False),
    ],
)
def test_r04_claims_and_disclaimers(text: str, violates: bool) -> None:
    assert ("R04_GUARANTEED_RETURN" in _ids(disclosed().agent(text))) is violates


def test_r04_customer_saying_it_is_not_a_violation() -> None:
    assert "R04_GUARANTEED_RETURN" not in _ids(disclosed().customer("is it guaranteed returns?"))


# ---- R08 / R09 escalation ----------------------------------------------------------------
def test_r08_fires_once_and_r09_on_each_pitch() -> None:
    call = (
        disclosed()
        .customer("i want to talk to a manager")
        .agent("i understand")
        .agent("special offer for you")
    )
    ids = _ids(call)
    assert ids.count("R08_ESCALATION_LATENCY") == 1
    assert ids.count("R09_POST_ESCALATION_PITCH") == 1


def test_r08_acknowledged_in_turn() -> None:
    ids = _ids(disclosed().customer("please stop calling me").agent("sure, we will not call you again"))
    assert "R08_ESCALATION_LATENCY" not in ids


def test_r09_not_before_trigger() -> None:
    assert "R09_POST_ESCALATION_PITCH" not in _ids(
        disclosed().agent("we have a special offer").customer("stop calling")
    )


# ---- R11 agent PII -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("your card 4111 1111 1111 1111 is blocked", EntityKind.CARD),
        ("your otp is 4 8 2 9", EntityKind.SECRET),
        ("please read back the code, it's 4829", EntityKind.SECRET),  # policy v2 cue "code"
        ("your pan is ABCDE1234F", EntityKind.PAN),
        ("account number 123456789012", EntityKind.ID),
    ],
)
def test_r11_agent_reads_identifier(text: str, kind: EntityKind) -> None:
    result = run_call(disclosed().agent(text).end())
    (v,) = [v for v in result.summary.violations if v.rule_id == "R11_AGENT_PII_UTTERANCE"]
    assert v.detail == f"agent said a full {kind.value}"
    assert f"[{kind.value}]" in str(v.evidence)


def test_r11_last_four_digits_and_customer_pii_are_fine() -> None:
    ids = _ids(disclosed().agent("card ending 1111").customer("my card is 4111 1111 1111 1111"))
    assert "R11_AGENT_PII_UTTERANCE" not in ids


def test_r02_window_of_two_turns_checked_at_call_end() -> None:
    data = yaml.safe_load(POLICY_TEXT)
    rule = next(r for r in data["rules"] if r["id"] == "R02_DISCLOSURE")
    rule["params"]["within_agent_turns"] = 2
    pipe = Pipeline(parse_policy(yaml.safe_dump(data)))
    late = CallBuilder().agent("hello").agent(DISCLOSURE).end()
    assert "R02_DISCLOSURE" not in run_call(late, pipe).rule_ids()
    short = CallBuilder().agent("this call is recorded").end()  # call ends after 1 of 2 allowed turns
    (v,) = run_call(short, pipe).summary.violations
    assert v.detail == "missing DISCLOSURE_AI within 1 agent turn(s)"
    assert "R02_DISCLOSURE" not in run_call(CallBuilder().agent(DISCLOSURE).end(), pipe).rule_ids()

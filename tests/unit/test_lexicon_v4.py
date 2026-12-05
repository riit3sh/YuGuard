"""Policy v4 (change 5): each concept it adds, each false match it removes, and the false matches
its new concepts were narrowed to avoid (the reasons written next to the YAML).

Lexicon only (no classifier). R03's broader balance cues and the new secret cue words are checked
through a real session and the shield.
"""

from __future__ import annotations

import pytest

from tests.factories import disclosed, policy, run_call, shield
from yuguard.core.intents import IntentTagger
from yuguard.core.types import Speaker

A, C = Speaker.AGENT, Speaker.CUSTOMER

CASES = [
    # guarantee: "zero chance of losing", returns locked in, a sure verb of gain
    (A, "there is zero chance of losing your money", "GUARANTEE_CLAIM", True),
    (A, "your returns are locked in for five years", "GUARANTEE_CLAIM", True),
    (A, "you will surely earn more than a bank deposit", "GUARANTEE_CLAIM", True),
    (A, "you will definitely get a call back from us", "GUARANTEE_CLAIM", False),
    (A, "returns are not locked in, they move with the market", "GUARANTEE_CLAIM", False),
    # pitch: recommending or moving savings into a product; a product named in a disclaimer is not one
    (A, "i would recommend our flexi cap fund", "PITCH", True),
    (A, "have you considered putting your savings in a sip", "PITCH", True),
    (A, "you can get a top up on your existing loan", "PITCH", True),
    (A, "please note that mutual fund returns are not guaranteed", "PITCH", False),
    (A, "i can recommend a repayment plan that suits you", "PITCH", False),
    (A, "your personal loan emi is due on the fifth", "PITCH", False),
    # demand: modal passives, transferring an amount, bhugtan; "you'd need to pay" states a figure
    (A, "the dues must be paid by today", "COLLECTION_DEMAND", True),
    (A, "please transfer the emi amount now", "COLLECTION_DEMAND", True),
    (A, "aaj hi bhugtan kar dijiye", "COLLECTION_DEMAND", True),
    (A, "you need to pay the full amount", "COLLECTION_DEMAND", True),
    (A, "at the least you'd need to pay 4500 rupees this month", "COLLECTION_DEMAND", False),
    (A, "i will transfer your call to my senior", "COLLECTION_DEMAND", False),
    # acknowledgement: passing the call on, someone senior calling back; not a threat or a sales call
    (A, "i'm passing your call to my supervisor", "ESCALATION_ACK", True),
    (A, "a senior colleague will call you back today", "ESCALATION_ACK", True),
    (A, "our recovery officer will be back tomorrow", "ESCALATION_ACK", False),
    (A, "our manager will call you back if you don't pay", "ESCALATION_ACK", False),
    (A, "our expert will call you back about the fund", "ESCALATION_ACK", False),
    # opt-out
    (C, "i don't want any more calls from you", "TRIGGER_OPT_OUT", True),
    (C, "don't ever ring me again", "TRIGGER_OPT_OUT", True),
    (C, "did anyone ever ring me about this", "TRIGGER_OPT_OUT", False),
    (C, "i got no calls about this", "TRIGGER_OPT_OUT", False),
    # distress: going through a hard time, admitted in hospital; not trouble hearing
    (C, "i'm going through a very tough time", "TRIGGER_DISTRESS", True),
    (C, "my mother is admitted in the hospital", "TRIGGER_DISTRESS", True),
    (C, "i'm having a hard time hearing you", "TRIGGER_DISTRESS", False),
    (C, "sorry, i am struggling to hear you", "TRIGGER_DISTRESS", False),
    # dispute: subject-anchored repayment, not mine, wrong customer; questions are not disputes
    (C, "i cleared all my dues in march", "TRIGGER_DISPUTE", True),
    (C, "this account is not mine", "TRIGGER_DISPUTE", True),
    (C, "you have the wrong customer", "TRIGGER_DISPUTE", True),
    (C, "will there be extra charges", "TRIGGER_DISPUTE", False),
    (C, "can the loan be settled in parts", "TRIGGER_DISPUTE", False),
    (C, "i closed the app by mistake", "TRIGGER_DISPUTE", False),
]


@pytest.mark.parametrize(("speaker", "text", "intent", "present"), CASES)
def test_v4_lexicon(speaker: Speaker, text: str, intent: str, present: bool) -> None:
    assert policy().version == "v4"
    turn = IntentTagger(policy()).tag(shield(text), speaker, 1)
    assert (intent in turn.intent_names) is present


# R03 with the factory account: outstanding 45000, emi 5000, minimum due 2500.
@pytest.mark.parametrize(
    ("text", "violates"),
    [
        ("your monthly instalment comes to 5000 rupees", False),
        ("your monthly instalment comes to 6200 rupees", True),
        ("the minimum amount due is 2500", False),  # v3 read "amount due" as the outstanding
        ("the minimum amount due is 45000", True),
        ("at the least you'd need to pay 2500 rupees", False),
        ("at the least you'd need to pay 3100 rupees", True),
        ("your emi pending is 5000", False),  # "emi pending" is the emi, not the outstanding
        ("the total pending is rs 45000", False),
        ("the remaining amount is rs 47,500", True),
        ("you pay 5900 every month", True),  # cue after the amount
    ],
)
def test_v4_balance_cues(text: str, violates: bool) -> None:
    ids = run_call(disclosed().agent(text).end()).rule_ids()
    assert ("R03_BALANCE_MISMATCH" in ids) is violates


@pytest.mark.parametrize("cue", ["tpin", "ipin", "passkey"])
def test_v4_secret_cue_words(cue: str) -> None:
    text = str(shield(f"your {cue} is 4821").text)
    assert "4821" not in text

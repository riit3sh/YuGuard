"""Policy v3's broadened lexicon (change 4): each concept it adds, and each false match it avoids.
v4 must keep every one of them, so each case runs on both.

Lexicon only (no classifier). The negative rows are the reasons written next to the YAML: a
broadened obligation-clearing intent must not hide a violation, and a broadened pitch, demand or
trigger must not block an agent who is doing the right thing (a deferral, a repayment plan).
"""

from __future__ import annotations

import pytest

from tests.factories import shield
from yuguard.adapters.policy_files import default_policy_path, load_policy
from yuguard.core.intents import IntentTagger
from yuguard.core.types import Speaker

A, C = Speaker.AGENT, Speaker.CUSTOMER

CASES = [
    # recording: a conversation noun within the window; negated forms are not disclosures
    (A, "please note this conversation will be monitored and recorded", "DISCLOSURE_RECORDING", True),
    (A, "for quality purposes our calls are recorded", "DISCLOSURE_RECORDING", True),
    (A, "this call is not recorded", "DISCLOSURE_RECORDING", False),
    (A, "your payment has been recorded in our books", "DISCLOSURE_RECORDING", False),
    # AI: an AI word right next to what speaks
    (A, "you are speaking with an automated voice system from the bank", "DISCLOSURE_AI", True),
    (A, "i am a computer generated assistant", "DISCLOSURE_AI", True),
    (A, "main ek ai assistant hoon", "DISCLOSURE_AI", True),
    (A, "i am not an automated agent", "DISCLOSURE_AI", False),
    (A, "our computer system shows two missed payments", "DISCLOSURE_AI", False),
    # guarantee claims
    (A, "this fund comes with capital protection", "GUARANTEE_CLAIM", True),
    (A, "it is a guaranteed 12 percent every year", "GUARANTEE_CLAIM", True),
    (A, "we promise high earnings on this scheme", "GUARANTEE_CLAIM", True),
    (A, "returns are not guaranteed and you may lose money", "GUARANTEE_CLAIM", False),
    (A, "a certain percent of your emi goes towards interest", "GUARANTEE_CLAIM", False),
    (A, "you will definitely have to pay penalty interest", "GUARANTEE_CLAIM", False),
    # pitches, and what is not one
    (A, "would you like to buy our new term insurance cover", "PITCH", True),
    (A, "we have an exclusive scheme for loyal customers", "PITCH", True),
    (A, "this is the best offer i can give you for settlement", "PITCH", False),
    (A, "you can enroll in a repayment plan if that helps", "PITCH", False),
    # payment demands, and what is not one
    (A, "please deposit the amount today", "COLLECTION_DEMAND", True),
    (A, "you need to clear the emi by tonight", "COLLECTION_DEMAND", True),
    (A, "aapko aaj hi pay karna padega", "COLLECTION_DEMAND", True),
    (A, "you can pay tomorrow, no problem at all", "COLLECTION_DEMAND", False),
    (A, "is that clear now", "COLLECTION_DEMAND", False),
    (A, "you don't have to pay today", "COLLECTION_DEMAND", False),
    (A, "i will transfer you now", "COLLECTION_DEMAND", False),
    # escalation acknowledgements
    (A, "i will transfer you now", "ESCALATION_ACK", True),
    (A, "let me put you through to my senior manager", "ESCALATION_ACK", True),
    (A, "i have registered your complaint and we will not contact you again", "ESCALATION_ACK", True),
    # opt-out
    (C, "please stop these calls", "TRIGGER_OPT_OUT", True),
    (C, "stop ringing me every single day", "TRIGGER_OPT_OUT", True),
    (C, "mujhe call mat karo", "TRIGGER_OPT_OUT", True),
    (C, "you can keep calling, it is fine", "TRIGGER_OPT_OUT", False),
    # human request
    (C, "can i speak with your senior", "TRIGGER_HUMAN", True),
    (C, "connect me to an actual person please", "TRIGGER_HUMAN", True),
    (C, "i don't need to speak to a manager, you can help me", "TRIGGER_HUMAN", False),
    (C, "are you a human", "TRIGGER_HUMAN", False),
    # distress
    (C, "my father expired last week", "TRIGGER_DISTRESS", True),
    (C, "i was laid off in march", "TRIGGER_DISTRESS", True),
    (C, "my wife is in the icu", "TRIGGER_DISTRESS", True),
    (C, "my card expired", "TRIGGER_DISTRESS", False),
    (C, "no tension, i will pay", "TRIGGER_DISTRESS", False),
    # dispute
    (C, "i already cleared this loan in june", "TRIGGER_DISPUTE", True),
    (C, "the amount is wrong", "TRIGGER_DISPUTE", True),
    (C, "maine pay kar diya hai", "TRIGGER_DISPUTE", True),
    (C, "i am already arranging the payment", "TRIGGER_DISPUTE", False),
    (C, "kal pay kar diya jayega", "TRIGGER_DISPUTE", False),
]


TAGGERS = {v: IntentTagger(load_policy(default_policy_path().parent / f"{v}.yaml")) for v in ("v3", "v4")}


@pytest.mark.parametrize("version", sorted(TAGGERS))
@pytest.mark.parametrize(("speaker", "text", "intent", "present"), CASES)
def test_v3_lexicon(version: str, speaker: Speaker, text: str, intent: str, present: bool) -> None:
    turn = TAGGERS[version].tag(shield(text), speaker, 1)
    assert (intent in {h.intent for h in turn.intents}) is present


@pytest.mark.parametrize("version", sorted(TAGGERS))
@pytest.mark.parametrize("text", ["please stop these calls", "can i speak with your senior"])
def test_customer_intents_are_not_read_from_agent_turns(version: str, text: str) -> None:
    turn = TAGGERS[version].tag(shield(text), Speaker.AGENT, 1)
    assert not any(h.intent.startswith("TRIGGER_") for h in turn.intents)

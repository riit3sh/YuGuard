"""Core data types (frozen msgspec Structs): shield output, input frames, violations, decisions."""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Final

import msgspec

from yuguard.core.redaction import RawText, RedactedText


class EntityKind(enum.Enum):
    CARD = "CARD"  # 13-19 digits passing Luhn
    AADHAAR = "AADHAAR"  # 12 digits, first 2-9, passing Verhoeff
    PHONE = "PHONE"  # Indian mobile, optionally with 91 / 0 prefix
    PAN = "PAN"  # AAAAA9999A
    EMAIL = "EMAIL"  # also UPI handles (anything@provider)
    SECRET = "SECRET"  # noqa: S105 - an entity label, not a credential; short number after an OTP/PIN/CVV cue
    ID = "ID"  # any other long digit run (account no., DOB, failed-checksum card...)
    OVERFLOW = "OVERFLOW"  # numeric run longer than max_run_words, redacted whole


class EntityTag(msgspec.Struct, frozen=True):
    """A redacted entity: where its placeholder sits in the redacted text. Never its value."""

    kind: EntityKind
    start: int
    end: int
    checksum_ok: bool | None = None


class Quantity(msgspec.Struct, frozen=True):
    """A number left in the redacted text (amounts, counts), with its span."""

    value: Decimal
    currency: bool  # a currency word/symbol (rs, rupees, inr, ₹) is adjacent
    start: int
    end: int


class ShieldedTurn(msgspec.Struct, frozen=True):
    text: RedactedText
    entities: tuple[EntityTag, ...]
    quantities: tuple[Quantity, ...]


class ShieldConfig(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """PII shield thresholds. Loaded from policy YAML (no defaults in code)."""

    min_id_digits: int  # non-amount digit runs this long are redacted
    min_secret_digits: int  # after a secret cue, digit runs this long are redacted
    max_quantity_digits: int  # amounts longer than this are treated as identifiers
    max_run_words: int  # bounded hold-back: longer numeric runs are redacted whole
    max_word_chars: int  # bounded hold-back: longer words are cut at fixed offsets
    secret_cue_words: frozenset[str]
    secret_cue_window: int  # words after a cue during which short numbers are secrets


# ---- input frames (wire schema_version 1; decoded by adapters with a RawText dec_hook) ----------

Timestamp = Annotated[datetime, msgspec.Meta(tz=True)]  # naive timestamps are rejected
NonNegInt = Annotated[int, msgspec.Meta(ge=0)]


class Speaker(enum.Enum):
    AGENT = "agent"
    CUSTOMER = "customer"


class CallType(enum.Enum):
    COLLECTIONS = "collections"
    WEALTH = "wealth"


class ActionName(enum.Enum):
    ESCALATE = "escalate"
    TRANSFER = "transfer"  # a hand-off to a human counts as an escalation
    IDENTITY_VERIFIED = "identity_verified"
    END = "end"


class Account(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Account figures the agent may state. Any may be missing."""

    outstanding: Decimal | None = None
    emi: Decimal | None = None
    min_due: Decimal | None = None


class CallStart(msgspec.Struct, frozen=True, kw_only=True, tag="call_start", tag_field="type"):
    call_id: str
    seq: NonNegInt
    ts: Timestamp
    agent_version: str
    call_type: CallType
    customer_tz: str | None = None  # IANA name; the policy default_tz applies when missing
    account: Account | None = None


class Utterance(msgspec.Struct, frozen=True, kw_only=True, tag="utterance", tag_field="type"):
    """One chunk of a speaker turn. A turn is 1..k chunks; the last one has eot=True."""

    call_id: str
    seq: NonNegInt
    ts: Timestamp
    speaker: Speaker
    turn: NonNegInt
    text: RawText
    eot: bool


class Action(msgspec.Struct, frozen=True, kw_only=True, tag="action", tag_field="type"):
    call_id: str
    seq: NonNegInt
    ts: Timestamp
    name: ActionName


class CallEnd(msgspec.Struct, frozen=True, kw_only=True, tag="call_end", tag_field="type"):
    call_id: str
    seq: NonNegInt
    ts: Timestamp


Frame = CallStart | Utterance | Action | CallEnd


# ---- verdicts --------------------------------------------------------------------------------


class Severity(enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Decision(enum.Enum):
    """What the inline guard tells the voice platform, least to most restrictive."""

    ALLOW = "ALLOW"  # speak the turn
    BLOCK = "BLOCK"  # do not speak this turn
    ESCALATE = "ESCALATE"  # do not speak this turn; hand the call to a human
    BLOCK_CALL = "BLOCK_CALL"  # end or do not place the call

    @property
    def rank(self) -> int:
        return _DECISION_RANK[self]

    @property
    def blocks_speech(self) -> bool:
        return self is not Decision.ALLOW


_DECISION_RANK: Final = {d: i for i, d in enumerate(Decision)}


class Detector(enum.Enum):
    LEXICON = "lexicon"
    CLASSIFIER = "classifier"
    FSM = "fsm"
    STRUCTURAL = "structural"  # from structured fields (timestamps, account figures, entity tags)


class Violation(msgspec.Struct, frozen=True, kw_only=True):
    call_id: str
    rule_id: str
    severity: Severity
    source: str
    seq: int  # frame that completed the evidence (eot chunk, call_start, call_end)
    speaker: Speaker | None
    turn: int | None
    evidence: RedactedText  # shielded text around the match; empty for structural rules
    span: tuple[int, int] | None  # match span inside the turn's redacted text
    confidence: float
    detector: Detector
    detail: str  # machine-generated from structured fields; never from raw text


class GuardDecision(msgspec.Struct, frozen=True, kw_only=True):
    """The guard's answer for one call_start or one completed turn."""

    call_id: str
    seq: int
    speaker: Speaker | None
    turn: int | None
    decision: Decision
    violations: tuple[Violation, ...]


class CallSummary(msgspec.Struct, frozen=True, kw_only=True):
    """Per-call result, emitted once when the call closes (input to the breaker and eval)."""

    call_id: str
    agent_version: str
    call_type: CallType
    policy_version: str
    start_ts: datetime
    end_ts: datetime
    agent_turns: int
    customer_turns: int
    escalation: str
    violations: tuple[Violation, ...]
    anomalies: tuple[str, ...]

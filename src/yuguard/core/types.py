"""Core data types (frozen msgspec Structs). Frames, violations and decisions are added in Phase 2/3."""

from __future__ import annotations

import enum
from decimal import Decimal

import msgspec

from yuguard.core.redaction import RedactedText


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


class ShieldConfig(msgspec.Struct, frozen=True, kw_only=True):
    """PII shield thresholds. Loaded from policy YAML (no defaults in code)."""

    min_id_digits: int  # non-amount digit runs this long are redacted
    min_secret_digits: int  # after a secret cue, digit runs this long are redacted
    max_quantity_digits: int  # amounts longer than this are treated as identifiers
    max_run_words: int  # bounded hold-back: longer numeric runs are redacted whole
    max_word_chars: int  # bounded hold-back: longer words are cut at fixed offsets
    secret_cue_words: frozenset[str]
    secret_cue_window: int  # words after a cue during which short numbers are secrets

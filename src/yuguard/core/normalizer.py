"""Text normalization and spoken-number parsing (English + Romanized Hindi multipliers).

Two layers:

1. :func:`normalize_word` makes one whitespace-delimited word canonical: zero-width characters
   removed, NFKC, casefold, every Unicode decimal digit (Devanagari, full-width, ...) mapped to
   ASCII. It works on a single complete word, so it is independent of how a turn was chunked.
2. :func:`lex` splits normalized words into typed tokens, and :func:`parse_numbers` groups
   number tokens into :class:`NumberGroup` s:

   - digit-by-digit speech  "four one one one"     -> four groups 4|1|1|1 (juxtaposed)
   - value speech           "one lakh fifty thousand" -> one group, value 150000
   - written forms          "1,50,000" "45,000.50" "1.5 crore" "5 lakh 50 thousand"
   - "double nine", "triple five", "oh" as zero next to numbers, "a hundred"

   Whether juxtaposed groups form an identifier or an amount is decided by the PII shield.

The number vocabulary is language, not policy, so it lives here; thresholds live in policy YAML.
"""

from __future__ import annotations

import enum
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

_ZERO_WIDTH: Final = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_SUBTOKEN_RE: Final = re.compile(r"\d+|[^\W\d_]+|[^\w\s]|_")


def _ascii_digit(ch: str) -> str:
    value = unicodedata.decimal(ch, None)
    return ch if value is None else str(value)


def normalize_word(raw_word: str) -> str:
    """Canonical form of one word. Pure function of the word alone."""
    if raw_word.isascii():
        # Fast path (most words): ASCII has no zero-width characters, NFKC leaves it unchanged,
        # casefold() equals lower() on it, and every digit is already ASCII.
        return "".join(raw_word.lower().split())
    return _normalize_general(raw_word)


def _normalize_general(raw_word: str) -> str:
    text = raw_word.translate(_ZERO_WIDTH)
    text = unicodedata.normalize("NFKC", text).casefold()
    if not text.isascii():
        text = "".join(_ascii_digit(ch) if ch.isdecimal() else ch for ch in text)
    # NFKC can introduce spaces (e.g. U+00A8); a word stays one word.
    return "".join(text.split())


class Kind(enum.Enum):
    DIGITS = "digits"
    UNIT = "unit"  # zero..nine
    TEEN = "teen"  # ten..nineteen
    TENS = "tens"  # twenty..ninety
    HUNDRED = "hundred"
    BIG = "big"  # thousand, lakh, crore, million, billion
    DOUBLE = "double"
    TRIPLE = "triple"
    POINT = "point"  # the word "point"
    DOT = "dot"  # "."
    AND = "and"
    ZERO_LIKE = "zero_like"  # "oh", "o": zero only next to other numbers
    A = "a"  # "a" as one before hundred/lakh
    CURRENCY = "currency"
    COMMA = "comma"
    SEP = "sep"  # - / + ( ) : # *
    LETTERS = "letters"
    OTHER = "other"


UNITS: Final = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
TEENS: Final = {
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
TENS: Final = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fourty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
BIGS: Final = {
    "thousand": 1_000,
    "hazaar": 1_000,
    "hazar": 1_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "million": 1_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "karod": 10_000_000,
    "billion": 1_000_000_000,
}
CURRENCY_WORDS: Final = frozenset({"rs", "inr", "rupee", "rupees", "rupaye", "rupaiye", "₹"})
_SEP_CHARS: Final = frozenset("-/+():#*")
_WORD_KINDS: Final = {
    **dict.fromkeys(UNITS, Kind.UNIT),
    **dict.fromkeys(TEENS, Kind.TEEN),
    **dict.fromkeys(TENS, Kind.TENS),
    **dict.fromkeys(BIGS, Kind.BIG),
    **dict.fromkeys(CURRENCY_WORDS, Kind.CURRENCY),
    "hundred": Kind.HUNDRED,
    "double": Kind.DOUBLE,
    "triple": Kind.TRIPLE,
    "point": Kind.POINT,
    "and": Kind.AND,
    "oh": Kind.ZERO_LIKE,
    "o": Kind.ZERO_LIKE,
    "a": Kind.A,
}
NUMERIC_KINDS: Final = frozenset(
    {
        Kind.DIGITS,
        Kind.UNIT,
        Kind.TEEN,
        Kind.TENS,
        Kind.HUNDRED,
        Kind.BIG,
        Kind.DOUBLE,
        Kind.TRIPLE,
        Kind.POINT,
        Kind.DOT,
        Kind.AND,
        Kind.ZERO_LIKE,
        Kind.A,
        Kind.CURRENCY,
        Kind.COMMA,
        Kind.SEP,
    }
)


@dataclass(frozen=True, slots=True)
class Token:
    kind: Kind
    text: str
    word: int  # index of the word this token came from (within its run)


# Subtokens that ``classify_subtoken`` maps to a NUMERIC_KINDS kind, apart from digit runs.
# Derived from the tables above, so it cannot drift from them.
_NUMERIC_SUBTOKENS: Final = frozenset(
    {w for w, k in _WORD_KINDS.items() if k in NUMERIC_KINDS} | {",", "."} | _SEP_CHARS
)


def is_numeric_subtoken(sub: str) -> bool:
    """``classify_subtoken(sub) in NUMERIC_KINDS``, without building and hashing the enum."""
    return sub in _NUMERIC_SUBTOKENS or sub.isdigit()


def classify_subtoken(sub: str) -> Kind:  # noqa: PLR0911 - one return per token class
    kind = _WORD_KINDS.get(sub)
    if kind is not None:
        return kind
    if sub.isdigit():
        return Kind.DIGITS
    if sub == ",":
        return Kind.COMMA
    if sub == ".":
        return Kind.DOT
    if sub in _SEP_CHARS:
        return Kind.SEP
    if sub.isalpha():
        return Kind.LETTERS
    return Kind.OTHER


def subtokens(norm_word: str) -> list[str]:
    return _SUBTOKEN_RE.findall(norm_word)


def lex(norm_words: Sequence[str]) -> list[Token]:
    return [
        Token(classify_subtoken(sub), sub, w) for w, word in enumerate(norm_words) for sub in subtokens(word)
    ]


@dataclass(frozen=True, slots=True)
class NumberGroup:
    """A parsed number. ``digits`` is its digit rendering; ``composed`` marks value speech."""

    digits: str
    value: Decimal
    composed: bool
    start: int  # token index, inclusive
    end: int  # token index, exclusive
    spoken_unit: bool = False  # a single unit word like "five" (rendered back as the word)


_INDIAN_GROUPING: Final = re.compile(r"\d{1,2}(,\d{2})*,\d{3}")
_WESTERN_GROUPING: Final = re.compile(r"\d{1,3}(,\d{3})+")


def _render(value: Decimal) -> str:
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), "f")


def _kind_at(tokens: Sequence[Token], i: int) -> Kind | None:
    return tokens[i].kind if 0 <= i < len(tokens) else None


def _single_digit(tok: Token) -> str | None:
    if tok.kind is Kind.UNIT:
        return str(UNITS[tok.text])
    if tok.kind is Kind.DIGITS and len(tok.text) == 1:
        return tok.text
    return None


def _small_int(tok: Token) -> int | None:
    """Value of a token that can sit in value speech (unit/teen/tens words or <=3-digit numbers)."""
    if tok.kind is Kind.UNIT:
        return UNITS[tok.text]
    if tok.kind is Kind.TEEN:
        return TEENS[tok.text]
    if tok.kind is Kind.TENS:
        return TENS[tok.text]
    if tok.kind is Kind.DIGITS and len(tok.text) <= 3 and (tok.text == "0" or tok.text[0] != "0"):
        return int(tok.text)
    return None


def _written_number(tokens: Sequence[Token], i: int) -> tuple[Decimal, int] | None:
    """Written digits starting at ``i``: comma grouping and/or a 1-2 digit decimal part.

    Returns (value, next_index), or None when tokens[i] is plain digits.
    """
    j = i + 1
    text = tokens[i].text
    while (
        _kind_at(tokens, j) is Kind.COMMA
        and _kind_at(tokens, j + 1) is Kind.DIGITS
        and tokens[j].word == tokens[j - 1].word
        and tokens[j + 1].word == tokens[j].word
    ):
        text += "," + tokens[j + 1].text
        j += 2
    grouped = j > i + 1
    if grouped and not (_INDIAN_GROUPING.fullmatch(text) or _WESTERN_GROUPING.fullmatch(text)):
        return None
    value = Decimal(text.replace(",", ""))
    has_decimal = (
        _kind_at(tokens, j) is Kind.DOT
        and _kind_at(tokens, j + 1) is Kind.DIGITS
        and len(tokens[j + 1].text) <= 2
        and tokens[j].word == tokens[j - 1].word
        and tokens[j + 1].word == tokens[j].word
    )
    if has_decimal:
        value = Decimal(f"{text.replace(',', '')}.{tokens[j + 1].text}")
        j += 2
    if not grouped and not has_decimal:
        return None
    return value, j


class _ValueSpeech:
    """Accumulator for value speech: "one lakh fifty thousand and twenty".

    Grammar: [small] (hundred [and] [small])? then any number of strictly decreasing BIG
    multipliers each followed by an optional smaller remainder.
    """

    def __init__(self, start: int) -> None:
        self.total = Decimal(0)
        self.current = Decimal(0)
        self.last: Kind | None = None
        self.last_big: int | None = None
        self.cur_start = start
        self.consumed = 0
        self.has_point = False
        self.has_hundred = False  # in the current segment (since the last BIG)


def _parse_value_speech(  # noqa: PLR0912, PLR0915 - a hand-written grammar reads best as one state machine
    tokens: Sequence[Token], i: int
) -> tuple[NumberGroup, int] | None:
    start = i
    acc = _ValueSpeech(start)
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        kind = tok.kind
        small = _small_int(tok)
        nxt = _kind_at(tokens, i + 1)
        if kind is Kind.A and nxt in (Kind.HUNDRED, Kind.BIG) and acc.last in (None, Kind.BIG):
            if acc.last is Kind.BIG:
                acc.cur_start = i
            acc.current = Decimal(1)
            acc.last = Kind.UNIT
        elif small is not None and kind is not Kind.DIGITS and acc.last in (None, Kind.HUNDRED, Kind.BIG):
            if kind is Kind.UNIT and acc.last is None and nxt not in (Kind.HUNDRED, Kind.BIG, Kind.POINT):
                break  # a lone unit word is digit speech, handled by the caller
            if acc.last is Kind.BIG:
                acc.cur_start = i
            acc.current += small
            acc.last = kind
        elif small is not None and kind is Kind.UNIT and acc.last is Kind.TENS:
            acc.current += small
            acc.last = Kind.UNIT
        elif (
            small is not None
            and kind is Kind.DIGITS
            and (
                (acc.last is None and nxt in (Kind.HUNDRED, Kind.BIG))
                or (acc.last is Kind.BIG and acc.last_big is not None and small < acc.last_big)
            )
        ):
            if acc.last is Kind.BIG:
                acc.cur_start = i
            acc.current = Decimal(small)
            acc.last = Kind.DIGITS
        elif (
            kind is Kind.HUNDRED
            and not acc.has_hundred
            and acc.last in (Kind.UNIT, Kind.TEEN, Kind.DIGITS, None)
        ):
            acc.current = (acc.current or Decimal(1)) * 100
            acc.last = Kind.HUNDRED
            acc.has_hundred = True
        elif kind is Kind.BIG and acc.last is not None and acc.last is not Kind.BIG:
            mult = BIGS[tok.text]
            if acc.last_big is not None and mult >= acc.last_big:
                # "five thousand five thousand": the second "five" starts a new group.
                i = acc.cur_start
                acc.current = Decimal(0)
                break
            acc.total += acc.current * mult
            acc.current = Decimal(0)
            acc.has_hundred = False
            acc.last = Kind.BIG
            acc.last_big = mult
        elif (
            kind is Kind.POINT
            and not acc.has_point
            and acc.last in (Kind.UNIT, Kind.TEEN, Kind.TENS, Kind.DIGITS)
            and acc.last_big is None
            and nxt in (Kind.UNIT, Kind.DIGITS)
        ):
            j = i + 1
            frac = ""
            while j < n and (d := _single_digit(tokens[j]) or _digits_text(tokens[j])) is not None:
                frac += d
                j += 1
            acc.current = Decimal(f"{_render(acc.current)}.{frac}")
            acc.has_point = True
            acc.last = Kind.DIGITS
            acc.consumed += j - i
            i = j
            continue
        elif (
            kind is Kind.AND
            and acc.last in (Kind.HUNDRED, Kind.BIG)
            and nxt in (Kind.UNIT, Kind.TEEN, Kind.TENS, Kind.DIGITS)
        ):
            pass
        else:
            break
        acc.consumed += 1
        i += 1
    if acc.consumed == 0:
        return None
    # Drop a trailing "and" that joined nothing.
    while i > start and tokens[i - 1].kind is Kind.AND:
        i -= 1
    value = acc.total + acc.current
    if acc.consumed == 1 and tokens[start].kind is Kind.UNIT:
        return None
    return NumberGroup(_render(value), value, True, start, i), i


def _digits_text(tok: Token) -> str | None:
    return tok.text if tok.kind is Kind.DIGITS else None


def _is_numeric_neighbour(kind: Kind | None) -> bool:
    return kind in (Kind.UNIT, Kind.DIGITS, Kind.DOUBLE, Kind.TRIPLE, Kind.ZERO_LIKE)


def parse_numbers(tokens: Sequence[Token]) -> list[NumberGroup | Token]:
    """Split a token run into number groups and pass-through tokens, left to right."""
    out: list[NumberGroup | Token] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        kind = tok.kind
        prev_is_group = bool(out) and isinstance(out[-1], NumberGroup) and out[-1].end == i
        # "double nine" / "triple 5"
        if kind in (Kind.DOUBLE, Kind.TRIPLE) and i + 1 < n and (d := _single_digit(tokens[i + 1])):
            times = 2 if kind is Kind.DOUBLE else 3
            digits = d * times
            out.append(NumberGroup(digits, Decimal(digits), False, i, i + 2))
            i += 2
            continue
        # "oh" / "o" as zero, only next to other numbers.
        if kind is Kind.ZERO_LIKE and (prev_is_group or _is_numeric_neighbour(_kind_at(tokens, i + 1))):
            out.append(NumberGroup("0", Decimal(0), False, i, i + 1))
            i += 1
            continue
        if kind is Kind.DIGITS:
            written = _written_number(tokens, i)
            if written is not None:
                value, j = written
                if _kind_at(tokens, j) is Kind.BIG:
                    value *= BIGS[tokens[j].text]
                    j += 1
                out.append(NumberGroup(_render(value), value, True, i, j))
                i = j
                continue
        if kind in (Kind.UNIT, Kind.TEEN, Kind.TENS, Kind.DIGITS, Kind.A, Kind.HUNDRED):
            parsed = _parse_value_speech(tokens, i)
            if parsed is not None:
                group, i = parsed
                out.append(group)
                continue
        if kind is Kind.UNIT:
            digit = str(UNITS[tok.text])
            out.append(NumberGroup(digit, Decimal(digit), False, i, i + 1, spoken_unit=True))
            i += 1
            continue
        if kind is Kind.DIGITS:
            out.append(NumberGroup(tok.text, Decimal(tok.text), False, i, i + 1))
            i += 1
            continue
        out.append(tok)
        i += 1
    return out

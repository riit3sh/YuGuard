"""Synthetic PII and the ways people (or an ASR engine) render numbers.

PII values are random but valid where a checksum exists (Luhn cards, Verhoeff Aadhaar), so the
shield sees realistic inputs. Renderings cover the forms the shield claims to handle (I1 scope).
"""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Final

from yuguard.core.checksums import luhn_check_digit, verhoeff_check_digit

DIGIT_WORDS: Final = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_TEENS: Final = (
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_TENS: Final = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_UPPER: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_LOWER: Final = "abcdefghijklmnopqrstuvwxyz"


def _digits(rng: random.Random, n: int) -> str:
    return "".join(rng.choice("0123456789") for _ in range(n))


# ---- PII values -------------------------------------------------------------------------------
def card(rng: random.Random) -> str:
    payload = rng.choice("3456") + _digits(rng, 14)
    return payload + luhn_check_digit(payload)


def aadhaar(rng: random.Random) -> str:
    payload = rng.choice("23456789") + _digits(rng, 10)
    return payload + verhoeff_check_digit(payload)


def phone(rng: random.Random) -> str:
    return rng.choice("6789") + _digits(rng, 9)


def account_number(rng: random.Random) -> str:
    return rng.choice("123456789") + _digits(rng, rng.randint(10, 15))


def pan(rng: random.Random) -> str:
    head = "".join(rng.choice(_UPPER) for _ in range(3)) + rng.choice("PCHFAT") + rng.choice(_UPPER)
    return head + _digits(rng, 4) + rng.choice(_UPPER)


def email(rng: random.Random) -> str:
    user = "".join(rng.choice(_LOWER) for _ in range(rng.randint(4, 9))) + _digits(rng, 2)
    return f"{user}@{rng.choice(['gmail', 'yahoo', 'outlook', 'rediffmail'])}.{rng.choice(['com', 'in'])}"


def otp(rng: random.Random) -> str:
    return _digits(rng, rng.choice([4, 6]))


PII_MAKERS: Final[dict[str, Callable[[random.Random], str]]] = {
    "card": card,
    "aadhaar": aadhaar,
    "phone": phone,
    "account": account_number,
    "pan": pan,
    "email": email,
    "otp": otp,
}


# ---- renderings ---------------------------------------------------------------------------------
def spoken_digits(rng: random.Random, digits: str) -> str:
    """Digit by digit, with "double"/"triple" runs and "oh" for zero now and then."""
    words: list[str] = []
    i = 0
    while i < len(digits):
        d = digits[i]
        if i + 2 < len(digits) and digits[i + 1] == d == digits[i + 2] and rng.random() < 0.5:
            words.append(f"triple {DIGIT_WORDS[int(d)]}")
            i += 3
        elif i + 1 < len(digits) and digits[i + 1] == d and rng.random() < 0.5:
            words.append(f"double {DIGIT_WORDS[int(d)]}")
            i += 2
        else:
            words.append("oh" if d == "0" and rng.random() < 0.3 else DIGIT_WORDS[int(d)])
            i += 1
    return " ".join(words)


def render_digits(rng: random.Random, digits: str) -> str:
    style = rng.random()
    if style < 0.35:
        return digits
    if style < 0.7:
        size = rng.choice([3, 4, 4, 5])
        sep = rng.choice([" ", " ", "-", " - "])
        return sep.join(digits[i : i + size] for i in range(0, len(digits), size))
    return spoken_digits(rng, digits)


def render_pan(rng: random.Random, value: str) -> str:
    return value if rng.random() < 0.6 else f"{value[:5]} {value[5:9]} {value[9]}"


def render_pii(rng: random.Random, kind: str, value: str) -> str:
    if kind == "pan":
        return render_pan(rng, value)
    if kind == "email":
        return value
    return render_digits(rng, value)


# ---- amounts ----------------------------------------------------------------------------------
def _under_100(n: int) -> list[str]:
    if n < 10:
        return [DIGIT_WORDS[n]]
    if n < 20:
        return [_TEENS[n - 10]]
    tens, unit = divmod(n, 10)
    return [_TENS[tens]] + ([DIGIT_WORDS[unit]] if unit else [])


def _under_1000(n: int) -> list[str]:
    hundreds, rest = divmod(n, 100)
    words = [DIGIT_WORDS[hundreds], "hundred"] if hundreds else []
    return words + (_under_100(rest) if rest or not hundreds else [])


def indian_words(n: int) -> str:
    if n == 0:
        return "zero"
    crore, rest = divmod(n, 10_000_000)
    lakh, rest = divmod(rest, 100_000)
    thousand, rest = divmod(rest, 1_000)
    words: list[str] = []
    for count, name in ((crore, "crore"), (lakh, "lakh"), (thousand, "thousand")):
        if count:
            words += [*_under_1000(count), name]
    if rest:
        words += _under_1000(rest)
    return " ".join(words)


def western_words(n: int) -> str:
    if n == 0:
        return "zero"
    words: list[str] = []
    for scale, name in ((1_000_000, "million"), (1_000, "thousand")):
        count, n = divmod(n, scale)
        if count:
            words += [*_under_1000(count), name]
    if n:
        words += _under_1000(n)
    return " ".join(words)


def indian_grouping(n: int) -> str:
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail])


def render_amount(rng: random.Random, n: int, styles: tuple[str, ...]) -> str:
    """Render a rupee amount in one of ``styles`` (names below; chosen per pack)."""
    style = rng.choice(styles)
    renderings = {
        "rs_digits": f"rs {n}",
        "rs_dot_digits": f"rs. {n}",
        "rupee_sign": f"₹{indian_grouping(n)}",
        "western_grouped": f"{n:,} rupees",
        "indian_grouped": f"rs {indian_grouping(n)}",
        "digits_rupees": f"{n} rupees",
        "words_indian": f"{indian_words(n)} rupees",
        "words_western": f"{western_words(n)} rupees",
        "rupees_words": f"rupees {indian_words(n)}",
        "digits_rupaye": f"{n} rupaye",
        "inr": f"inr {n}",
    }
    return renderings[style]

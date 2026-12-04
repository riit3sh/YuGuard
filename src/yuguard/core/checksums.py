"""Checksums used to classify detected numbers.

They only decide which label a redacted number gets ([CARD], [AADHAAR], ...). They never decide
whether a number is redacted: a 16-digit run that fails Luhn is still redacted (as [ID]).
"""

from __future__ import annotations

from typing import Final

# Verhoeff dihedral-group tables (D5), as published by Verhoeff (1969).
_VERHOEFF_D: Final = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P: Final = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)
_VERHOEFF_INV: Final = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def _is_ascii_digits(number: str) -> bool:
    return number.isascii() and number.isdigit()


def luhn_ok(number: str) -> bool:
    """True if ``number`` (ASCII digits only) passes the Luhn mod-10 check."""
    if not _is_ascii_digits(number):
        return False
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = ord(ch) - 48
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def verhoeff_ok(number: str) -> bool:
    """True if ``number`` (ASCII digits only, check digit last) passes the Verhoeff check."""
    if not _is_ascii_digits(number):
        return False
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][ord(ch) - 48]]
    return c == 0


def luhn_check_digit(payload: str) -> str:
    """Check digit that makes ``payload + digit`` pass Luhn (used by the simulator and tests)."""
    for d in "0123456789":
        if luhn_ok(payload + d):
            return d
    msg = "payload must be ASCII digits"
    raise ValueError(msg)


def verhoeff_check_digit(payload: str) -> str:
    """Check digit that makes ``payload + digit`` pass Verhoeff (used by the simulator and tests)."""
    if not _is_ascii_digits(payload):
        msg = "payload must be ASCII digits"
        raise ValueError(msg)
    c = 0
    for i, ch in enumerate(reversed(payload)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[(i + 1) % 8][ord(ch) - 48]]
    return str(_VERHOEFF_INV[c])

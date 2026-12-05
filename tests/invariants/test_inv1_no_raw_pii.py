"""I1 No raw PII in outputs.

Shield half (Phase 1): for PII in many spoken and written forms, embedded in random sentences
and split into random chunks, no streamed emission and no final redacted text contains the PII
value. End-to-end half (Phase 4): the whole ``yuguard run`` pipeline runs in a subprocess on
simulated held-out and dev calls, and every output file, stdout and stderr are scanned for the
PII the simulator injected in either pack.

Scope (docs/invariants.md): cards (Luhn), Aadhaar (Verhoeff), Indian mobiles, account numbers
(9-18 digits), PAN, emails, and OTP-style secrets after a cue word, rendered as digits, grouped
digits, digit-by-digit speech, double/triple speech, pair speech or a mix. Not in scope: PII
interrupted by unrelated words, spelled-out emails, PII in languages other than English digits.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from tests.factories import shield_chunks
from tests.strategies import (
    DIGIT_WORDS,
    aadhaar_numbers,
    account_numbers,
    card_numbers,
    chunkings,
    emails,
    pan_numbers,
    phone_numbers,
    render_digits,
    render_pan,
    sentence_around,
)

_NON_DIGIT = re.compile(r"\D")
SRC_DIR = Path(__file__).resolve().parents[2] / "src"


def _outputs(chunks: list[str]) -> list[str]:
    turn, emissions = shield_chunks(chunks)
    return [str(turn.text), *emissions]


def _assert_digits_absent(digits: str, outputs: list[str]) -> None:
    for out in outputs:
        # Compare on digits only, so a leak with any separators or spacing is still caught.
        assert digits not in _NON_DIGIT.sub("", out), out


@given(st.data(), st.one_of(card_numbers(), aadhaar_numbers(), phone_numbers(), account_numbers()))
def test_numeric_pii_never_survives(data: st.DataObject, number: str) -> None:
    text = data.draw(sentence_around(data.draw(render_digits(number))))
    _assert_digits_absent(number, _outputs(data.draw(chunkings(text))))


@given(st.data(), phone_numbers())
def test_phone_with_country_code(data: st.DataObject, number: str) -> None:
    rendered = data.draw(st.sampled_from(["+91 ", "+91-", "91", "0"])) + data.draw(render_digits(number))
    text = data.draw(sentence_around(rendered))
    _assert_digits_absent(number, _outputs(data.draw(chunkings(text))))


@given(st.data(), pan_numbers())
def test_pan_never_survives(data: st.DataObject, pan: str) -> None:
    text = data.draw(sentence_around(data.draw(render_pan(pan))))
    for out in _outputs(data.draw(chunkings(text))):
        # Letter O and digit 0 compare equal: a PAN ending in O once leaked as "abcde 12340".
        compact = re.sub(r"[^a-z0-9]", "", out.lower()).replace("o", "0")
        assert pan.lower().replace("o", "0") not in compact, out


@given(st.data(), emails)
def test_email_never_survives(data: st.DataObject, email: str) -> None:
    text = data.draw(sentence_around(email))
    for out in _outputs(data.draw(chunkings(text))):
        assert email.lower() not in out, out


@given(
    st.data(),
    st.sampled_from(["otp", "OTP", "pin", "CVV", "password"]),
    st.text("0123456789", min_size=3, max_size=7),
)
def test_secret_after_cue_never_survives(data: st.DataObject, cue: str, secret: str) -> None:
    rendered = data.draw(render_digits(secret))
    text = data.draw(sentence_around(f"{cue} is {rendered}"))
    _assert_digits_absent(secret, _outputs(data.draw(chunkings(text))))


# ---- end-to-end half (Phase 4) ----------------------------------------------------------------------
E2E_SEED = 4242
E2E_CALLS = 300
# Every pack: each out-of-sample pack gets --calls, dev a quarter (as in `run`).
E2E_PACKS = {"blind2": E2E_CALLS, "blind": E2E_CALLS, "heldout": E2E_CALLS, "dev": E2E_CALLS // 4}
_SPOKEN = {w: str(i) for i, w in enumerate(DIGIT_WORDS)} | {"oh": "0"}
_REPEAT = re.compile(r"\b(double|triple)\s+(zero|one|two|three|four|five|six|seven|eight|nine|oh|\d)\b")
_WORD = re.compile(r"\b(zero|one|two|three|four|five|six|seven|eight|nine|oh)\b")
_BETWEEN_DIGITS = re.compile(r"(?<=\d)[\s\-.,/]+(?=\d)")


def digit_view(text: str) -> str:
    """Text with spoken digits turned into digits and separators between digits removed, so a
    leaked number is found whatever form it was written in."""
    text = text.lower()
    text = _REPEAT.sub(lambda m: _SPOKEN.get(m[2], m[2]) * (2 if m[1] == "double" else 3), text)
    text = _WORD.sub(lambda m: _SPOKEN[m[1]], text)
    return _BETWEEN_DIGITS.sub("", text)


def alnum_view(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower()).replace("o", "0")


def _leaks(text: str, values: list[str]) -> list[str]:
    digits, alnum, lower = digit_view(text), alnum_view(text), text.lower()
    found = []
    for value in values:
        if "@" in value:
            hit = value.lower() in lower
        elif value.isdigit():
            hit = value in digits
        else:  # PAN
            hit = value.lower().replace("o", "0") in alnum
        if hit:
            found.append(value)
    return found


def _injected_pii(pack: str, calls: int) -> list[str]:
    from tests.factories import policy  # noqa: PLC0415
    from yuguard.sim.generator import Oracle  # noqa: PLC0415
    from yuguard.sim.pack import load_pack  # noqa: PLC0415
    from yuguard.sim.stream import calls_in_start_order  # noqa: PLC0415

    values: set[str] = set()
    for call in calls_in_start_order(load_pack(pack), Oracle(policy()), E2E_SEED, calls):
        values.update(call.pii)
    # Short secrets (OTP/PIN, 4-6 digits) also occur by chance in timestamps and counts, so a
    # file-wide scan cannot tell a leak from a coincidence; the shield half above covers them.
    return sorted(v for v in values if not (v.isdigit() and len(v) < 8))


def _turn_texts(frames_file: Path) -> str:
    turns: dict[tuple[str, int], list[tuple[int, str]]] = {}
    for line in frames_file.read_bytes().splitlines():
        try:
            frame = json.loads(line)
        except ValueError:
            continue  # the malformed copies the simulator adds
        if frame.get("type") == "utterance":
            turns.setdefault((frame["call_id"], frame["turn"]), []).append((frame["seq"], frame["text"]))
    return "\n".join("".join(t for _, t in sorted(set(chunks))) for chunks in turns.values())


def test_end_to_end_no_pii_in_any_output(tmp_path: Path) -> None:
    """Run the whole CLI pipeline in a subprocess; scan every output file, stdout and stderr."""
    out = tmp_path / "out"
    argv = [
        "run",
        "--out",
        str(out),
        "--calls",
        str(E2E_CALLS),
        "--seed",
        str(E2E_SEED),
        "--packs",
        ",".join(E2E_PACKS),
    ]
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "yuguard", *argv, "--workers", "2", "--replicates", "50"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PYTHONPATH": str(SRC_DIR)},
        timeout=300,
    )
    assert result.returncode == 0, result.stderr
    inputs: set[Path] = set()
    values: list[str] = []
    for pack, calls in E2E_PACKS.items():
        injected = _injected_pii(pack, calls)
        frames_file = out / pack / "input" / "frames.jsonl"
        visible = _leaks(_turn_texts(frames_file), injected)
        # Not vacuous: the scanner sees (nearly) every injected value in the input it was given.
        assert len(injected) >= 10, pack
        assert len(visible) >= 0.95 * len(injected), (pack, sorted(set(injected) - set(visible)))
        inputs.add(frames_file)
        values += injected
    assert len(values) >= 40
    scanned = 0
    for path in sorted(out.rglob("*")):
        if path.is_file() and path not in inputs:
            assert _leaks(path.read_text(encoding="utf-8"), values) == [], path.relative_to(out)
            scanned += 1
    assert scanned >= 10
    assert _leaks(result.stdout, values) == []
    assert _leaks(result.stderr, values) == []

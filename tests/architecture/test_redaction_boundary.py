"""Only the PII shield may read raw text or mint RedactedText.

``RawText.expose_for_shield`` and ``redaction._mint`` are the two doors between raw and
redacted text. This test scans every module in src/ and fails if any other module uses them.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from yuguard.core.redaction import EMPTY_REDACTED, RawText, RedactedText

SRC = Path(__file__).resolve().parents[2] / "src" / "yuguard"
ALLOWED = {"core/pii_shield.py", "core/redaction.py"}
DOORS = {"expose_for_shield", "_mint", "_MINT_TOKEN"}


def _uses(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in DOORS:
            found.add(node.attr)
        elif isinstance(node, ast.Name) and node.id in DOORS:
            found.add(node.id)
        elif isinstance(node, ast.ImportFrom):
            found.update(a.name for a in node.names if a.name in DOORS)
    return found


@pytest.mark.parametrize("path", sorted(SRC.rglob("*.py")), ids=lambda p: p.relative_to(SRC).as_posix())
def test_only_shield_opens_the_doors(path: Path) -> None:
    rel = path.relative_to(SRC).as_posix()
    if rel in ALLOWED:
        return
    assert _uses(path) == set(), f"{rel} touches raw/redacted doors"


def test_raw_text_never_shows_its_content() -> None:
    raw = RawText("card 4111111111111111")
    for shown in (repr(raw), str(raw), f"{raw}", f"{raw!r}", "%s" % (raw,)):  # noqa: UP031
        assert "4111" not in shown
    assert len(raw) == 21
    assert raw == RawText("card 4111111111111111")
    assert raw != "card 4111111111111111"
    assert hash(raw) == hash(RawText("other"))


def test_redacted_text_cannot_be_forged() -> None:
    with pytest.raises(TypeError):
        RedactedText("4111111111111111")
    with pytest.raises(TypeError):
        RedactedText("x", object())


def test_redacted_slice_and_join_stay_redacted() -> None:
    assert isinstance(EMPTY_REDACTED.slice(0, 0), RedactedText)
    joined = RedactedText.join_redacted([EMPTY_REDACTED, EMPTY_REDACTED], sep=" | ")
    assert isinstance(joined, RedactedText)
    with pytest.raises(ValueError, match="separator"):
        RedactedText.join_redacted([EMPTY_REDACTED], sep="1")

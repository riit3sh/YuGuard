"""Check SUBMISSION.md against the challenge template: at most 800 words, the five header fields
and the eight numbered sections, in order. Exit 1 with the problems listed otherwise."""

from __future__ import annotations

import re
import sys
from pathlib import Path

MAX_WORDS = 800
HEADER = (
    "Submission Header:",
    "Candidate Name:",
    "Institution & Roll Identifier:",
    "GitHub Repository Link:",
    "Target Commit Hash:",
)
SECTIONS = (
    "Problem Definition",
    "Solution Approach",
    "User Interface Design",
    "System Architecture & Technical Approach",
    "Invariants, Concurrency & Edge Conditions",
    "Empirical Benchmarks & Performance Metrics",
    "Trade-Off Analysis & Scalability Limits",
    "AI Assistance Audit Log",
)


def problems(text: str) -> list[str]:
    found: list[str] = []
    words = len(text.split())
    if words > MAX_WORDS:
        found.append(f"{words} words (limit {MAX_WORDS})")
    found.extend(f"header field missing: {field}" for field in HEADER if field not in text)
    sha = re.search(r"Target Commit Hash:\**\s*`?([0-9a-f]{7,40})`?", text)
    if sha is None:
        found.append("Target Commit Hash is not a 7-40 character hex SHA")
    last = -1
    for number, title in enumerate(SECTIONS, start=1):
        match = re.search(rf"^#+\s*{number}\.\s*{re.escape(title)}", text, flags=re.MULTILINE)
        if match is None:
            found.append(f"section {number} missing: {title}")
        elif match.start() < last:
            found.append(f"section {number} out of order: {title}")
        else:
            last = match.start()
    return found


def main(argv: list[str]) -> int:
    path = Path(argv[1] if len(argv) > 1 else "SUBMISSION.md")
    text = path.read_text(encoding="utf-8")
    found = problems(text)
    for problem in found:
        print(f"{path}: {problem}")
    if not found:
        print(f"{path}: ok, {len(text.split())} words")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

"""Architecture fitness test: ``yuguard.core`` must stay pure.

Pure means no I/O, no logging, no wall clock, no randomness, no env vars, no adapters,
no sklearn, and no built-in ``hash()`` (salted per process, so it breaks determinism).
The checker is tested on bad snippets too, so an empty core cannot pass trivially.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

CORE_DIR = Path(__file__).resolve().parents[2] / "src" / "yuguard" / "core"

FORBIDDEN_MODULES = frozenset(
    {
        "asyncio",
        "concurrent",
        "http",
        "io",
        "logging",
        "multiprocessing",
        "os",
        "pathlib",
        "pickle",
        "random",
        "secrets",
        "shutil",
        "socket",
        "sqlite3",
        "subprocess",
        "sys",
        "tempfile",
        "threading",
        "time",
        "urllib",
        "sklearn",
    }
)
FORBIDDEN_PREFIXES = ("yuguard.adapters",)
FORBIDDEN_BUILTINS = frozenset(
    {"open", "print", "input", "exec", "eval", "compile", "__import__", "breakpoint", "hash"}
)
FORBIDDEN_CLOCK_ATTRS = frozenset({"now", "utcnow", "today"})


def find_violations(source: str, filename: str = "<snippet>") -> list[str]:
    """Return a readable list of purity violations in ``source``."""
    tree = ast.parse(source, filename=filename)
    problems: list[str] = []

    def check_module(name: str, line: int) -> None:
        top = name.split(".", maxsplit=1)[0]
        if top in FORBIDDEN_MODULES or name.startswith(FORBIDDEN_PREFIXES):
            problems.append(f"{filename}:{line}: imports {name}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                check_module(alias.name, node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            check_module(node.module, node.lineno)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_BUILTINS:
                problems.append(f"{filename}:{node.lineno}: calls {func.id}()")
            elif isinstance(func, ast.Attribute) and func.attr in FORBIDDEN_CLOCK_ATTRS:
                problems.append(f"{filename}:{node.lineno}: reads the wall clock via .{func.attr}()")
    return problems


def core_files() -> list[Path]:
    return sorted(CORE_DIR.rglob("*.py"))


def test_core_directory_exists() -> None:
    assert CORE_DIR.is_dir()
    assert core_files(), "core package has no Python files"


@pytest.mark.parametrize("path", core_files(), ids=lambda p: p.relative_to(CORE_DIR).as_posix())
def test_core_module_is_pure(path: Path) -> None:
    problems = find_violations(path.read_text(encoding="utf-8"), filename=path.name)
    assert problems == []


@pytest.mark.parametrize(
    ("snippet", "expected"),
    [
        ("import os", "imports os"),
        ("import logging.handlers", "imports logging.handlers"),
        ("from time import perf_counter", "imports time"),
        ("from yuguard.adapters.cli import main", "imports yuguard.adapters.cli"),
        ("import sklearn.linear_model", "imports sklearn.linear_model"),
        ("open('x')", "calls open()"),
        ("print('raw text')", "calls print()"),
        ("shard = hash(call_id) % 8", "calls hash()"),
        ("from datetime import datetime\nts = datetime.now()", "reads the wall clock via .now()"),
        ("import datetime\nd = datetime.date.today()", "reads the wall clock via .today()"),
    ],
)
def test_checker_catches_violation(snippet: str, expected: str) -> None:
    problems = find_violations(snippet)
    assert any(expected in p for p in problems), problems


def test_checker_accepts_pure_code() -> None:
    clean = (
        "from __future__ import annotations\n"
        "import hashlib\n"
        "from datetime import datetime, timedelta\n"
        "from zoneinfo import ZoneInfo\n"
        "def shard(call_id: str, n: int) -> int:\n"
        "    digest = hashlib.blake2b(call_id.encode(), digest_size=8).digest()\n"
        "    return int.from_bytes(digest, 'big') % n\n"
        "def local(ts: datetime, tz: str) -> datetime:\n"
        "    return ts.astimezone(ZoneInfo(tz)) + timedelta(0)\n"
    )
    assert find_violations(clean) == []

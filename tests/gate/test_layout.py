"""The repository keeps the layout limits, and the check notices violations."""

from __future__ import annotations

import sys  # import the gate tools
from pathlib import Path  # repository root

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "qa"))
import layout  # noqa: E402 - developer tool, not part of the package
import lint_js  # noqa: E402

EMPTY_ALLOWED = {"FILE_LINES": {}, "FUNCTION_LINES": {}, "NESTING": {}}
# Four blocks inside each other; the elif chain above adds no level.
DEEP = """
def deep(items):
    for item in items:
        if item:
            while item:
                with item:
                    pass
"""
FLAT = """
def flat(value):
    if value == 1:
        return 1
    elif value == 2:
        return 2
    elif value == 3:
        for part in [value]:
            if part:
                return 3
    return 0
"""


def problems(path: str, text: str, allowed: dict = EMPTY_ALLOWED) -> list[str]:
    """Violations of one made-up file. Args: path; text; tables. Returns: lines."""
    return layout.judge(layout.file_measures(path, text), allowed)


def test_the_repository_keeps_the_limits():
    """Every tracked code file, apart from the listed exceptions."""
    assert layout.check(ROOT) == []
    # A check that sees no files would pass as well.
    assert len(layout.tracked_code(ROOT)) > 60


@pytest.mark.parametrize(
    ("path", "text", "found"),
    [
        ("src/a.py", "x = 1\n" * 500, []),
        ("src/a.py", "x = 1\n" * 501, ["src/a.py: FILE_LINES 501, limit 500"]),
        ("docker/a.sh", "#!/bin/sh\n" * 151,
         ["docker/a.sh: FILE_LINES 151, limit 150"]),
        ("tools/a.py", 'if __name__ == "__main__":\n' + "    x = 1\n" * 150,
         ["tools/a.py: FILE_LINES 151, limit 150"]),
        # A module below src is no entry script.
        ("src/a.py", 'if __name__ == "__main__":\n' + "    x = 1\n" * 150, []),
        ("src/a.py", "def long():\n" + "    x = 1\n" * 80,
         ["src/a.py::long: FUNCTION_LINES 81, limit 80"]),
        ("src/a.py", 'def documented():\n    """Doc.\n\n    More.\n    """\n'
         + "    x = 1\n" * 79, []),
        ("src/a.py", DEEP, ["src/a.py::deep: NESTING 4, limit 3"]),
        ("src/a.py", FLAT, []),
    ],
)  # fmt: skip
def test_limits(path, text, found):
    """Size, entry size, function length and nesting each have a limit."""
    assert problems(path, text) == found


@pytest.mark.parametrize(
    ("lines", "recorded", "found"),
    [
        (600, 600, []),
        (550, 600, []),
        (601, 600, ["src/a.py: FILE_LINES grew from 600 to 601"]),
        (500, 600, ["src/a.py: within the limit, remove it from FILE_LINES"]),
    ],
)
def test_an_exception_only_shrinks(lines, recorded, found):
    """A listed file may not grow, and a fixed one has to leave the list."""
    allowed = {**EMPTY_ALLOWED, "FILE_LINES": {"src/a.py": (recorded, "reason")}}
    assert problems("src/a.py", "x = 1\n" * lines, allowed) == found


def test_an_exception_without_its_file_is_stale():
    """Deleted files do not stay on the list."""
    allowed = {**EMPTY_ALLOWED, "FILE_LINES": {"src/gone.py": (600, "reason")}}
    assert problems("src/a.py", "x = 1\n", allowed) == [
        "src/gone.py: gone, remove it from FILE_LINES"
    ]


def javascript(value: int) -> dict:
    """A linter finding. Args: value complexity. Returns: diagnostic."""
    message = f"function `shaded` has a complexity of {value}. Maximum is 10."
    return {"code": "eslint(complexity)", "filename": "a.js", "message": message}


def test_javascript_ratchet():
    """New and grown findings fail, a listed one passes, a fixed one is stale."""
    allowed = {("a.js", "complexity", "shaded"): (18, "reason")}
    assert lint_js.judge([javascript(18)], allowed) == []
    assert len(lint_js.judge([javascript(19)], allowed)) == 1
    # Without an entry even a smaller value fails.
    assert len(lint_js.judge([javascript(12)], {})) == 1
    # An entry without its finding has to be removed.
    assert lint_js.judge([], allowed) == [
        "a.js: shaded is clean, remove it from JAVASCRIPT"
    ]

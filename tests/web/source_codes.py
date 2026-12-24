"""Error and warning codes as the Python sources write them.

Usage: ``error_codes(python_files(PACKAGE))``. The sources are read, not run, so a
new code is found before anybody has triggered it.
"""
from __future__ import annotations

import ast  # read the sources
import re  # shape of a code
from collections.abc import Iterator  # walk results
from pathlib import Path  # source files

import relief_anything
from relief_anything.contracts import VARIANTS

PACKAGE = Path(relief_anything.__file__).parent  # the real code
FAKE_FOLDER = Path(__file__).parent / "fakes"  # the test doubles
CODE = re.compile(r"[a-z][a-z0-9_]+")  # snake_case, as the page expects
ERROR_CALLS = {"ReliefError", "ApiError", "error_response"}  # first argument: code
WARNING_LISTS = {"found", "codes", "warnings", "notes"}  # lists that collect them


def python_files(folder: Path) -> list[Path]:
    """All sources below a folder, in a stable order."""
    return sorted(folder.rglob("*.py"))


def _name_of(node: ast.expr) -> str:
    """Last part of a name such as ``result.warnings``, else ""."""
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _strings(node: ast.AST) -> Iterator[str]:
    """Code-like texts inside an expression; dictionary keys do not count."""
    if isinstance(node, ast.JoinedStr):
        # f"plate_too_small_{variant}" stands for one code per variant.
        start = node.values[0]
        if isinstance(start, ast.Constant) and str(start.value).endswith("_"):
            yield from (f"{start.value}{variant}" for variant in VARIANTS)
        return
    # Plain text: a code only when it looks like one.
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str) and CODE.fullmatch(node.value):
            yield node.value
        return
    # Keys of a subscript are names of fields, not codes.
    if isinstance(node, ast.Subscript):
        return
    # Conditions, lists and tuples are searched in all their parts.
    for child in ast.iter_child_nodes(node):
        yield from _strings(child)


def _assignments(node: ast.AST) -> Iterator[tuple[ast.expr, ast.expr]]:
    """(target, value) pairs; unpacked tuples are matched by position."""
    if not isinstance(node, ast.Assign):
        return
    for target in node.targets:
        # ``a.state, a.error = "failed", "code"`` assigns two things at once.
        if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
            yield from zip(target.elts, node.value.elts, strict=True)
        else:
            yield target, node.value


def _error_expressions(node: ast.AST) -> Iterator[ast.expr]:
    """Expressions of a node that hold an error code."""
    if isinstance(node, ast.Call) and _name_of(node.func) in ERROR_CALLS:
        yield from node.args[:1]
    # Stored states name their reason: error="server_restarted".
    if isinstance(node, ast.keyword) and node.arg == "error":
        yield node.value
    # job.error = "code", alone or unpacked.
    for target, value in _assignments(node):
        if isinstance(target, ast.Attribute) and target.attr == "error":
            yield value
    # Workers report failures as ("error", code, detail).
    if isinstance(node, ast.Tuple) and len(node.elts) > 1:
        first = node.elts[0]
        if isinstance(first, ast.Constant) and first.value == "error":
            yield node.elts[1]


def _warning_expressions(node: ast.AST) -> Iterator[ast.expr]:
    """Expressions of a node that hold warning codes."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        # found.append("code") and its relatives.
        collects = node.func.attr in ("append", "extend")
        if collects and _name_of(node.func.value) in WARNING_LISTS:
            yield from node.args
    # BuildResult(warnings=[...]) and SurfacePreview(notes=(...)).
    if isinstance(node, ast.keyword) and node.arg in ("warnings", "notes"):
        yield node.value
    # notes = ("code",) if something else ()
    for target, value in _assignments(node):
        if _name_of(target) in ("warnings", "notes"):
            yield value


def _returned_tuples(node: ast.AST) -> Iterator[ast.expr]:
    """``return ("a_code",)``, the way a cut-out reports its warnings."""
    if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple):
        if all(isinstance(element, ast.Constant) for element in node.value.elts):
            yield node.value


def _codes(files: list[Path], *finders) -> set[str]:
    """Run finders over every node of every file."""
    found = set()
    trees = [ast.parse(file.read_text()) for file in files]
    for node in (node for tree in trees for node in ast.walk(tree)):
        # Each finder knows one way of writing a code.
        for finder in finders:
            for expression in finder(node):
                found.update(_strings(expression))
    return found


def error_codes(files: list[Path]) -> set[str]:
    """Codes of all errors the sources raise or store."""
    return _codes(files, _error_expressions)


def warning_codes(files: list[Path]) -> set[str]:
    """Codes of all warnings; tuple returns count in the photo AI only."""
    cut_out = [file for file in files if "photo_ai" in str(file)]
    collected = _codes(files, _warning_expressions)
    return collected | _codes(cut_out, _returned_tuples)

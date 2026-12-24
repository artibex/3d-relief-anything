"""Measure the layout numbers of code files: length and nesting depth.

Usage: ``file_measures(path, text)``; ``layout.py`` judges the numbers.
"""

from __future__ import annotations

import ast  # functions and their blocks

# The limits of the gate.
MODULE_LINES = 500  # every script and module
ENTRY_LINES = 150  # a script somebody starts: arguments plus calls
FUNCTION_LINES = 80  # a Python function without its docstring
NESTING_DEPTH = 3  # blocks inside each other within one function
# Statements that open a block, and the two kinds of functions.
BLOCKS = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith,
          ast.Try, ast.TryStar, ast.Match)  # fmt: skip
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def is_entry_script(path: str, text: str) -> bool:
    """Whether a file is started directly and not only imported.

    Args: path relative to the root; text of the file. Returns: bool.
    """
    if path.startswith("src/"):
        return False  # package modules, started through one console script
    # A shebang or a main guard marks a script.
    main_guard = "if __name__ == " in text and "__main__" in text
    return text.startswith("#!") or main_guard


def line_span(node: ast.stmt) -> int:
    """Lines a statement covers. Args: node. Returns: line count."""
    return (node.end_lineno or node.lineno) - node.lineno + 1


def function_length(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """Lines of a function from ``def`` to its end, without the docstring.

    Args: node function. Returns: line count.
    """
    length = line_span(node)
    # Docstrings are mandatory and must not count against the limit.
    if ast.get_docstring(node) is not None:
        length -= line_span(node.body[0])
    return length


def nesting_depth(node: ast.AST, depth: int = 0) -> int:
    """Deepest block level below a node; an ``elif`` adds none.

    Args: node; depth of the node itself. Returns: deepest level.
    """
    deepest = depth
    for child in ast.iter_child_nodes(node):
        # A nested function is measured on its own.
        if isinstance(child, FUNCTIONS):
            continue
        step = int(isinstance(child, BLOCKS))
        # ast stores "elif" as an If inside the else part of an If.
        elif_chain = isinstance(node, ast.If) and node.orelse == [child]
        if elif_chain and isinstance(child, ast.If):
            step = 0
        # The deepest branch below decides.
        deepest = max(deepest, nesting_depth(child, depth + step))
    return deepest


def python_measures(path: str, text: str) -> list[tuple[str, str, int, int]]:
    """Length and nesting of every function of a Python file.

    Args: path; text. Returns: (table name, "file::function", value, limit).
    """
    measures = []
    for node in ast.walk(ast.parse(text)):
        # Every function counts, also methods and inner functions.
        if isinstance(node, FUNCTIONS):
            key = f"{path}::{node.name}"
            measures.append(
                ("FUNCTION_LINES", key, function_length(node), FUNCTION_LINES)
            )
            # Nesting is judged on the same key in its own table.
            measures.append(("NESTING", key, nesting_depth(node), NESTING_DEPTH))
    return measures


def file_measures(path: str, text: str) -> list[tuple[str, str, int, int]]:
    """All layout numbers of one file.

    Args: path; text. Returns: (table name, key, value, limit).
    """
    limit = ENTRY_LINES if is_entry_script(path, text) else MODULE_LINES
    measures = [("FILE_LINES", path, len(text.splitlines()), limit)]
    # Function numbers exist for Python only; oxlint measures JavaScript.
    if path.endswith(".py"):
        measures += python_measures(path, text)
    return measures

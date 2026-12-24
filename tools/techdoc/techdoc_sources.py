"""Collect the Python and JavaScript modules of the application.

Python is read with ``ast``; JavaScript with the few patterns this code base
uses: a comment at the top of a file and above every top level function.
"""

from __future__ import annotations

import ast  # Python modules
import re  # JavaScript declarations

# Folders whose modules make up the documented software.
PYTHON_ROOTS = ("src/", "tools/", "docker/")
JAVASCRIPT_ROOT = "src/relief_anything/web/static/js/"
# A top level function or arrow function of a module.
JAVASCRIPT_FUNCTION = re.compile(
    r"^(export )?(?:async )?function (\w+)\s*(\([^)]*\))"
    r"|^(export )?const (\w+) = (?:async )?(\([^)]*\)|\w+) =>",
)
JAVASCRIPT_IMPORT = re.compile(r'from "([^"]+)";')


def signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Parameters and return type as written. Args: node. Returns: text."""
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"({ast.unparse(node.args)}){returns}"


def function_entry(name: str, parameters: str, node: ast.AST) -> dict:
    """One documented item. Args: name; signature; node. Returns: entry."""
    return {
        "name": name,
        "signature": parameters,
        "doc": ast.get_docstring(node) or "",
    }


def python_functions(body: list, prefix: str = "") -> list[dict]:
    """Functions and classes of a body, methods with their class name.

    Args: statements; prefix of the names. Returns: entries in file order.
    """
    entries = []
    for node in body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            name = prefix + node.name
            entries.append(function_entry(name, signature(node), node))
        elif isinstance(node, ast.ClassDef):
            entries.append(function_entry(node.name, " (class)", node))
            # Methods follow their class.
            entries += python_functions(node.body, f"{node.name}.")
    return entries


def python_module(path: str, text: str) -> dict:
    """Describe one Python module. Args: path; text. Returns: entry."""
    tree = ast.parse(text)
    doc = ast.get_docstring(tree) or ""
    return {
        "path": path,
        "purpose": doc.split("\n\n")[0].replace("\n", " "),
        "doc": doc,
        "functions": python_functions(tree.body),
    }


def is_python_module(path: str) -> bool:
    """Whether a tracked file is documented as Python. Args: path. Returns: bool."""
    return path.endswith(".py") and path.startswith(PYTHON_ROOTS)


def is_javascript_module(path: str) -> bool:
    """Whether a tracked file is one of the own scripts. Args: path. Returns: bool."""
    inside = path.startswith(JAVASCRIPT_ROOT) and path.endswith(".js")
    # The language tables are texts, not code.
    return inside and "/lang/" not in path


def comment_above(lines: list[str], index: int) -> str:
    """The comment block directly above a line.

    Args: lines of the file; index of the declaration. Returns: its text.
    """
    block = []
    for line in reversed(lines[:index]):
        stripped = line.strip()
        # Line comments and JSDoc blocks both count.
        if not stripped.startswith(("//", "/*", "*")):
            break
        block.append(stripped.lstrip("/* ").removesuffix("*/").rstrip())
    return "\n".join(part for part in reversed(block) if part)


def header_comment(lines: list[str]) -> str:
    """The comment at the top of a file. Args: lines. Returns: its text."""
    block = []
    for line in lines:
        # The first other line ends the header.
        if not line.startswith("//"):
            break
        block.append(line.lstrip("/ "))
    return " ".join(block)


def javascript_functions(lines: list[str]) -> list[dict]:
    """Top level functions of a module. Args: lines. Returns: entries."""
    functions = []
    for index, line in enumerate(lines):
        found = JAVASCRIPT_FUNCTION.match(line)
        if not found:
            continue
        # The first three groups are a "function", the others an arrow.
        exported, name, parameters, arrow_export, arrow, arguments = found.groups()
        functions.append(
            {
                "name": name or arrow,
                "signature": parameters or arguments,
                "exported": bool(exported or arrow_export),
                "doc": comment_above(lines, index),
            }
        )
    return functions


def javascript_module(path: str, text: str) -> dict:
    """Describe one JavaScript module. Args: path; text. Returns: entry."""
    lines = text.split("\n")
    return {
        "path": path,
        "purpose": header_comment(lines),
        "imports": sorted(set(JAVASCRIPT_IMPORT.findall(text))),
        "functions": javascript_functions(lines),
    }

"""Who may import whom: the layers of the package, read from the import lines.

The web package is the outermost layer; the command line may only reach into it to
start the server. Engine and export stay free of the service around them.
"""

from __future__ import annotations

import ast  # import statements of every module
from pathlib import Path  # package folder

import pytest

SOURCE = Path(__file__).resolve().parents[2] / "src"
PACKAGE = "relief_anything"
# The one function outside web that may import from it: the serve command.
MAY_USE_WEB = {("relief_anything.cli", "serve")}
# Layer -> the parts of the package it may import, besides itself.
ALLOWED = {
    "engine": {"contracts", "svg_scan", "units"},
    "export": {"contracts", "units"},
    "runtime": {"contracts", "units"},
}


def part_of(module: str) -> str:
    """First name below the package. Args: module. Returns: "" for the root."""
    return module.split(".")[1] if "." in module else ""


def imported_names(node: ast.AST, package: str) -> list[str]:
    """Full module names one statement imports.

    Args: node of the tree; package that relative imports start from.
    Returns: names, empty for every other node.
    """
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    # Every other node than an import names no module.
    if not isinstance(node, ast.ImportFrom):
        return []
    base = node.module or ""
    # "from .. import x" climbs up from the own package.
    if node.level:
        parts = package.split(".")
        parents = parts[: len(parts) - node.level + 1]
        base = ".".join([*parents, base] if base else parents)
    # "from package import web" names a module as much as "package.web" does.
    if base == PACKAGE:
        return [f"{base}.{alias.name}" for alias in node.names]
    return [base]


def imports_of(tree: ast.AST, package: str, function: str = ""):
    """Every import of a module, also the ones inside functions.

    Args: tree; package of the module; function around the tree.
    Returns: pairs of (enclosing function or "", imported name).
    """
    for node in ast.iter_child_nodes(tree):
        inside = function
        # Imports below a function count as that function's.
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            inside = node.name
        for name in imported_names(node, package):
            yield function, name
        # Branches, classes and functions may hold imports, too.
        yield from imports_of(node, package, inside)


def violations(module: str, source: str, is_package: bool = False) -> list[str]:
    """Imports of one module that break the layering.

    Args: module dotted name; source text; is_package True for an __init__.py.
    Returns: one line per forbidden import.
    """
    package = module if is_package else module.rpartition(".")[0]
    own, found = part_of(module), []
    for function, name in imports_of(ast.parse(source), package):
        if name.split(".")[0] != PACKAGE:
            continue  # third party and standard library
        target = part_of(name)
        # Only web itself and the serve command may name the web package.
        foreign_web = target == "web" and own != "web"
        if foreign_web and (module, function) not in MAY_USE_WEB:
            found.append(f"{module} imports {name}")
        # The inner layers name what they may use.
        elif own in ALLOWED and target not in ALLOWED[own] | {own}:
            found.append(f"{module} imports {name}")
    return found


def modules() -> list[tuple[str, Path]]:
    """All modules of the package. Returns: (dotted name, file) in path order."""
    found = []
    for path in sorted((SOURCE / PACKAGE).rglob("*.py")):
        parts = path.relative_to(SOURCE).with_suffix("").parts
        # A package is named after its folder.
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        found.append((name, path))
    return found


def test_the_layers_hold():
    """No module of the package imports against the direction of the layers."""
    found = []
    # Each file is read once and judged by its own module name.
    for name, path in modules():
        text = path.read_text(encoding="utf-8")
        found += violations(name, text, path.name == "__init__.py")
    assert found == []
    # A walk that sees no files would pass as well.
    assert {part_of(name) for name, _ in modules()} >= {*ALLOWED, "web", "photo_ai"}


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("relief_anything.build", "from relief_anything.web import errors"),
        ("relief_anything.build", "import relief_anything.web.jobs"),
        ("relief_anything.build", "from relief_anything import web"),
        ("relief_anything.photo_ai.cutout", "from ..web import errors"),
        ("relief_anything.cli", "def build():\n    from .web import app"),
        # At module level even the command line may not load the web server.
        ("relief_anything.cli", "from relief_anything.web.app import create_app"),
        ("relief_anything.engine.model", "from relief_anything import runtime"),
        ("relief_anything.export.layout", "from relief_anything.web import errors"),
        ("relief_anything.runtime.names", "from relief_anything import build"),
    ],
)
def test_a_forbidden_import_is_found(module, source):
    """The check bites for every rule and every way to write an import."""
    assert len(violations(module, source)) == 1


def test_allowed_imports_pass():
    """The serve command starts the web server; web may use everything."""
    serve = "def serve():\n    from relief_anything.web.app import create_app"
    assert violations("relief_anything.cli", serve) == []
    # Relative imports inside a layer are read the same way.
    inner = "from relief_anything.build import Backends\nfrom .errors import ApiError"
    assert violations("relief_anything.web.jobs", inner) == []

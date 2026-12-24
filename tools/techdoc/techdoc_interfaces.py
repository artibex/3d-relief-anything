"""Collect what an operator or client sees: HTTP routes, settings and compose.

Routes and settings are read from the Python sources with ``ast``, compose
files with the small YAML parser of techdoc.
"""

from __future__ import annotations

import ast  # routers and the settings record
import re  # table rows and variables

from techdoc_yaml import parse_yaml  # compose files without a dependency

# Decorator names that declare a route.
HTTP_METHODS = ("get", "post", "put", "patch", "delete")
SETTINGS_FILE = "src/relief_anything/runtime/settings.py"
SETTINGS_PREFIX = "RELIEF_"
# A row of the settings table in the README: name, default, meaning.
SETTINGS_ROW = re.compile(r"^\| `(RELIEF_\w+)` \|([^|]*)\|([^|]*)\|", re.MULTILINE)
COMPOSE_FILE = re.compile(r"(^|/)docker-compose[\w.-]*\.yml$")
# ${NAME} or ${NAME:-default} inside a compose file.
COMPOSE_VARIABLE = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


def router_prefix(call: ast.Call) -> str:
    """Path prefix given to a router. Args: APIRouter(...) call. Returns: text."""
    given = [word.value for word in call.keywords if word.arg == "prefix"]
    return ast.literal_eval(given[0]) if given else ""


def router_prefixes(tree: ast.Module) -> dict[str, str]:
    """Names of the routers of a module with their path prefix.

    Args: parsed module. Returns: variable name -> prefix.
    """
    prefixes = {"app": ""}  # routes declared on the application itself
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        # "router = APIRouter(...)" names a router.
        if ast.unparse(node.value.func).endswith("APIRouter"):
            prefixes[ast.unparse(node.targets[0])] = router_prefix(node.value)
    return prefixes


def route_of(decorator: ast.expr, prefixes: dict) -> tuple[str, str] | None:
    """Method and address when a decorator declares a route.

    Args: decorator; known routers. Returns: (METHOD, address) or None.
    """
    if not isinstance(decorator, ast.Call) or not decorator.args:
        return None
    target = decorator.func
    # Only "<router>.<method>(path)" counts.
    if not isinstance(target, ast.Attribute) or target.attr not in HTTP_METHODS:
        return None
    # Decorators of other objects are not routes.
    router = ast.unparse(target.value)
    if router not in prefixes:
        return None
    # The prefix of the router is part of the address.
    address = prefixes[router] + ast.literal_eval(decorator.args[0])
    # Written the way the HTTP request shows it.
    return target.attr.upper(), address


def module_routes(path: str, text: str) -> list[dict]:
    """Routes declared by decorators in one module.

    Args: path; text. Returns: method, address, handler, module and docstring.
    """
    tree = ast.parse(text)
    prefixes = router_prefixes(tree)
    handlers = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    # A handler may carry several route decorators.
    return [
        {
            "method": found[0],
            "address": found[1],
            "handler": node.name,
            "module": path,
            "doc": ast.get_docstring(node) or "",
        }
        for node in handlers
        for decorator in node.decorator_list
        if (found := route_of(decorator, prefixes))
    ]


def readme_meanings(readme: str) -> dict[str, tuple[str, str]]:
    """Default and meaning of every variable in the README table.

    Args: README text. Returns: name -> (default, meaning).
    """
    return {
        name: (default.strip(), meaning.strip())
        for name, default, meaning in SETTINGS_ROW.findall(readme)
    }


def settings_fields(text: str, readme: str) -> list[dict]:
    """The RELIEF_* variables that the service reads.

    Args: text of settings.py; README text. Returns: entries in code order.
    """
    described = readme_meanings(readme)
    record = next(
        node
        for node in ast.parse(text).body
        if isinstance(node, ast.ClassDef) and node.name == "Settings"
    )
    entries = []
    # Every annotated field of the record is one variable.
    for node in record.body:
        if not isinstance(node, ast.AnnAssign) or node.value is None:
            continue
        # The variable name mirrors the field name.
        name = SETTINGS_PREFIX + ast.unparse(node.target).upper()
        entries.append(
            {
                "name": name,
                "type": ast.unparse(node.annotation),
                "default": ast.unparse(node.value),
                "meaning": described.get(name, ("", ""))[1],
            }
        )
    return entries


def leading_comment(lines: list[str]) -> str:
    """The comment block at the top. Args: lines. Returns: its text."""
    block = []
    for line in lines:
        # The first other line ends the header.
        if not line.startswith("#"):
            break
        block.append(line.lstrip("# "))
    return " ".join(block)


def service_comment(lines: list[str], name: str) -> str:
    """The comment line above a service. Args: lines; name. Returns: text."""
    for index, line in enumerate(lines):
        # A comment on the line before belongs to the service.
        if line.strip() == f"{name}:" and index and "#" in lines[index - 1]:
            return lines[index - 1].strip().lstrip("# ")
    return ""


def describe_value(value: object) -> str:
    """A compose value as one short line. Args: parsed value. Returns: text."""
    if isinstance(value, dict):
        return ", ".join(f"{k}: {describe_value(v)}" for k, v in value.items())
    # Lists read best as a comma separated line.
    if isinstance(value, list):
        return ", ".join(describe_value(item) for item in value)
    return "" if value is None else str(value)


def compose_services(document: dict, lines: list[str]) -> list[dict]:
    """Services of a parsed compose file. Args: document; lines. Returns: list."""
    services = document.get("services") or {}
    return [
        {
            "name": name,
            "purpose": service_comment(lines, name),
            "keys": [(key, describe_value(value)) for key, value in body.items()],
        }
        for name, body in services.items()
    ]


def compose_file(path: str, text: str) -> dict:
    """Describe one compose file. Args: path; text. Returns: entry."""
    lines = text.split("\n")
    return {
        "path": path,
        "purpose": leading_comment(lines),
        "services": compose_services(parse_yaml(text), lines),
        "variables": sorted(set(COMPOSE_VARIABLE.findall(text))),
    }

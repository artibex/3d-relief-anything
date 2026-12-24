"""techdoc: build the technical documentation of this repository as static HTML.

Usage: ``python3 tools/techdoc/techdoc.py --out public`` (``make docs``).
Python 3.12 standard library only; the repository is read, never executed.
"""

from __future__ import annotations

import argparse  # output folder
import sys  # exit status
from pathlib import Path  # files

# Collectors: what operators and clients see.
from techdoc_interfaces import (
    COMPOSE_FILE,
    SETTINGS_FILE,
    compose_file,
    module_routes,
    settings_fields,
)

# Renderer, repository access and the collectors of the modules.
from techdoc_pages import site_pages
from techdoc_repo import read_text, revision, tracked_files
from techdoc_sources import (
    is_javascript_module,
    is_python_module,
    javascript_module,
    python_module,
)

# Summary of the CI files.
from techdoc_workflows import WORKFLOW_PATH_PATTERN, parse_workflow

ROOT = Path(__file__).resolve().parents[2]  # tools/techdoc/techdoc.py
# Guides written by hand, linked from the start page.
DOCUMENT_PREFIXES = ("README.md", "docs/")


def build_model(root: Path) -> dict:
    """Collect everything the pages show.

    Args: root of a git checkout. Returns: model.
    """
    paths = tracked_files(root)
    modules = [path for path in paths if is_python_module(path)]
    # Only the application itself declares routes.
    routes = [
        route
        for path in modules
        if path.startswith("src/")
        for route in module_routes(path, read_text(root, path))
    ]
    return {
        "commit": revision(root),
        "documents": [
            p for p in paths if p.startswith(DOCUMENT_PREFIXES) and p.endswith(".md")
        ],
        "python": [python_module(path, read_text(root, path)) for path in modules],
        "javascript": [
            javascript_module(path, read_text(root, path))
            for path in paths
            if is_javascript_module(path)
        ],
        "routes": sorted(routes, key=lambda r: (r["address"], r["method"])),
        # The README table holds the meaning of every variable.
        "settings": settings_fields(
            read_text(root, SETTINGS_FILE), read_text(root, "README.md")
        ),
        "compose": [
            compose_file(path, read_text(root, path))
            for path in paths
            if COMPOSE_FILE.search(path)
        ],
        "workflows": [
            parse_workflow(path, read_text(root, path))
            for path in paths
            if WORKFLOW_PATH_PATTERN.match(path)
        ],
    }


def write_site(model: dict, out: Path) -> int:
    """Write all pages. Args: model; output folder. Returns: page count."""
    pages = site_pages(model)
    for name, content in pages.items():
        target = out / name
        # Module pages live in a folder of their own.
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return len(pages)


def main() -> int:
    """Build the site. Args: none (command line). Returns: exit status."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="output folder")
    out = parser.parse_args().out
    # The count shows at a glance that something was found.
    print(f"techdoc: {write_site(build_model(ROOT), out)} pages in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

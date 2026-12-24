"""Exceptions of the gate: code that was over a limit when the limit came.

Usage: read by ``tools/qa/layout.py`` and ``tools/qa/lint_js.py``. A listed
value may not grow; once it is within the limit, the entry has to go. Add
entries only with a reason, never to get a new violation through.
"""

from __future__ import annotations

# File -> (lines it had, reason). Limits: 500 lines, entry scripts 150.
FILE_LINES: dict[str, tuple[int, str]] = {
    "tests/web/test_api.py": (552, "split by package web, remove after its merge"),
    "tests/web/ui_check.py": (493, "browser walk of package ui, over the entry limit"),
}

# "file::function" -> (value it had, reason). Python functions: 80 lines.
FUNCTION_LINES: dict[str, tuple[int, str]] = {}

# "file::function" -> (depth it had, reason). Python nesting: 3 blocks.
NESTING: dict[str, tuple[int, str]] = {
    "src/relief_anything/engine/svg.py::_strip_external": (
        4, "package web rewrites the SVG checks"),
    "src/relief_anything/export/flush.py::flush_matrix": (
        4, "package ui: colour pairs inside purge tables"),
    "tests/web/test_surface.py::test_uploads_do_not_mix": (
        4, "package web: threads inside the test"),
    "tests/web/ui_check.py::main": (
        5, "package ui: browser walk in nested contexts"),
}

# (file, rule, function or "") -> (value or count it had, reason). See
# tools/qa/oxlintrc.json for the limits.
JAVASCRIPT: dict[tuple[str, str, str], tuple[int, str]] = {
    ("src/relief_anything/web/static/js/colours.js", "complexity", "shaded"): (
        18, "package ui: colour ramp with one branch per hue range"),
    ("src/relief_anything/web/static/js/app.js", "complexity", "change"): (
        11, "package ui: one branch per control"),
    ("src/relief_anything/web/static/js/mesh.js", "complexity", "addRow"): (
        12, "package ui: mesh walls have one case per side"),
    ("src/relief_anything/web/static/js/dom.js", "max-params", "choice"): (
        6, "package ui: builder of a choice list"),
    ("src/relief_anything/web/static/js/stage.js", "no-unused-vars", "element"): (
        1, "package ui: unused import, remove it"),
}

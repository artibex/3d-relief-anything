"""Exceptions of the gate: code that was over a limit when the limit came.

Usage: read by ``tools/qa/layout.py`` and ``tools/qa/lint_js.py``. A listed
value may not grow; once it is within the limit, the entry has to go. Add
entries only with a reason, never to get a new violation through.
"""

from __future__ import annotations

# File -> (lines it had, reason). Limits: 500 lines, entry scripts 150.
FILE_LINES: dict[str, tuple[int, str]] = {}

# "file::function" -> (value it had, reason). Python functions: 80 lines.
FUNCTION_LINES: dict[str, tuple[int, str]] = {}

# "file::function" -> (depth it had, reason). Python nesting: 3 blocks.
NESTING: dict[str, tuple[int, str]] = {}

# (file, rule, function or "") -> (value or count it had, reason). See
# tools/qa/oxlintrc.json for the limits.
JAVASCRIPT: dict[tuple[str, str, str], tuple[int, str]] = {}

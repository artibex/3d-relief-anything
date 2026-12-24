"""Run the pinned JavaScript linter and hold its findings against the ratchet.

Usage: ``python3 tools/qa/lint_js.py OXLINT FILE...`` with the binary from
``tools/qa/fetch_tool.sh oxlint``. Exit 1 on a new or grown finding and on a
ratchet entry that is no longer needed.
"""

from __future__ import annotations

import json  # report of the linter
import re  # function name and value inside a message
import subprocess  # run the linter
import sys  # arguments and exit status
from pathlib import Path  # configuration and sources

import ratchet  # known exceptions, next to this file

# The rules and limits of the linter.
CONFIG = Path(__file__).resolve().with_name("oxlintrc.json")
# oxlint names the function or identifier in quotes or backticks.
NAMED = re.compile(r"[`']([^`']+)[`']")
# "complexity of 18", "too many parameters (6)", "too many lines (91)".
VALUE = re.compile(r"(?:complexity of |\()(\d+)")


def finding_key(diagnostic: dict) -> tuple[tuple[str, str, str], int]:
    """Identify a finding independent of its line.

    Args: diagnostic of oxlint. Returns: ((file, rule, name), value or 1).
    """
    rule = diagnostic["code"].split("(")[-1].rstrip(")")
    message = diagnostic["message"]
    # Line numbers move too easily to identify a finding.
    name = NAMED.search(message)
    value = VALUE.search(message)
    key = (diagnostic["filename"], rule, name.group(1) if name else "")
    # Findings without a number are counted instead.
    return key, int(value.group(1)) if value else 1


def judge(diagnostics: list[dict], allowed: dict) -> list[str]:
    """Compare all findings with the ratchet.

    Args: diagnostics; allowed (file, rule, name) -> (value, reason).
    Returns: one line per problem.
    """
    found: dict[tuple[str, str, str], list] = {}
    for diagnostic in diagnostics:
        key, value = finding_key(diagnostic)
        entry = found.setdefault(key, [0, diagnostic["message"]])
        # Numbers keep the maximum, plain findings add up.
        counted = VALUE.search(diagnostic["message"]) is None
        entry[0] = entry[0] + value if counted else max(entry[0], value)
    problems = []
    # New findings and grown numbers fail.
    for key, (value, message) in found.items():
        recorded = allowed.get(key)
        if recorded is None or value > recorded[0]:
            problems.append(f"{key[0]}: [{key[1]}] {message}")
    # An entry that no finding needs anymore is stale.
    gone = [key for key in allowed if key not in found]
    problems += [f"{key[0]}: {key[2]} is clean, remove it from JAVASCRIPT"
                 for key in gone]  # fmt: skip
    return sorted(problems)


def run_linter(binary: str, files: list[str]) -> list[dict]:
    """Lint the files and read the report.

    Args: binary path of oxlint; files to check. Returns: diagnostics.
    """
    report = subprocess.run(  # noqa: S603 - pinned binary, own arguments
        [binary, "--config", str(CONFIG), "--format", "json", *files],
        capture_output=True,
        text=True,
        check=False,  # findings are judged below, not by the exit status
    ).stdout
    # A crash leaves no JSON and fails here.
    result = json.loads(report)
    # A run that read nothing would pass silently.
    if result["number_of_files"] != len(files):
        raise RuntimeError(f"oxlint read {result['number_of_files']} of {len(files)}")
    return result["diagnostics"]


def main() -> int:
    """Lint the given files. Args: none. Returns: exit status."""
    # The first argument is the binary, the rest are files.
    binary, *files = sys.argv[1:]
    problems = judge(run_linter(binary, files), ratchet.JAVASCRIPT)
    # One line per problem, then the count that CI logs show.
    for line in problems:
        print(line)
    print(f"TOTAL {len(problems)} JavaScript violation(s) in {len(files)} files")
    # The exit status is what make and CI judge.
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

"""Layout limits: file size, function length and nesting depth.

Usage: ``python3 tools/qa/layout.py [ROOT]`` prints one line per violation and
exits 1 when there is one. Python 3.12 standard library only.
"""

from __future__ import annotations

import subprocess  # tracked files
import sys  # root argument and exit status
from pathlib import Path  # files

import ratchet  # known exceptions, next to this file
from measures import file_measures  # the numbers of one file

CODE_SUFFIXES = (".py", ".js", ".sh", ".css", ".html")
# Third party code: copied checkers and libraries are not ours to shape.
VENDORED = ("/vendor/", ".github/qa/")
# Exception tables of ratchet.py that hold layout numbers.
TABLES = ("FILE_LINES", "FUNCTION_LINES", "NESTING")


def judge(measures: list, allowed: dict) -> list[str]:
    """Compare the numbers with the limits and the exception tables.

    Args: measures of all files; allowed table name -> {key: (value, reason)}.
    Returns: one line per violation.
    """
    problems = []
    # (table, key) -> (largest value, its limit)
    worst: dict[tuple[str, str], tuple[int, int]] = {}
    # Methods of equal name in one file share a key: the largest counts.
    for table, key, value, limit in measures:
        if value >= worst.get((table, key), (0, limit))[0]:
            worst[table, key] = (value, limit)
    # A listed value may stay or shrink while it is above the limit.
    for (table, key), (value, limit) in worst.items():
        recorded = allowed[table].get(key)
        if recorded is None and value > limit:
            problems.append(f"{key}: {table} {value}, limit {limit}")
        # An entry whose code is fixed has to leave the list.
        elif recorded and value <= limit:
            problems.append(f"{key}: within the limit, remove it from {table}")
        elif recorded and value > recorded[0]:
            problems.append(f"{key}: {table} grew from {recorded[0]} to {value}")
    # An entry without its code is stale.
    for table, entries in allowed.items():
        gone = [key for key in entries if (table, key) not in worst]
        problems += [f"{key}: gone, remove it from {table}" for key in gone]
    return sorted(problems)


def tracked_code(root: Path) -> list[str]:
    """Code files git knows, without third party code.

    Args: root of the repository. Returns: relative paths.
    """
    listing = subprocess.run(  # noqa: S603 - fixed program and arguments
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    # Deleted but not yet staged files are skipped.
    return [
        path
        for path in listing.split("\0")
        if path.endswith(CODE_SUFFIXES)
        and not any(part in f"/{path}" for part in VENDORED)
        and (root / path).is_file()
    ]


def check(root: Path) -> list[str]:
    """All violations of the repository.

    Args: root. Returns: lines; raises when git cannot list the files.
    """
    measures = []
    # Every file contributes its own numbers.
    for path in tracked_code(root):
        measures += file_measures(path, (root / path).read_text(encoding="utf-8"))
    allowed = {name: getattr(ratchet, name) for name in TABLES}
    return judge(measures, allowed)


def main() -> int:
    """Print the violations. Args: none. Returns: exit status."""
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    # Without an argument the current folder is checked.
    problems = check(root)
    # One line per problem, then the count that CI logs show.
    for line in problems:
        print(line)
    print(f"TOTAL {len(problems)} layout violation(s)")
    # Any violation fails the run.
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

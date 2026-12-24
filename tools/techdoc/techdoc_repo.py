"""Repository access of techdoc: tracked files, texts and the documented revision.

Only files that git tracks are documented, so local and ignored files never
show up. Nothing of the repository is executed.
"""

from __future__ import annotations

import os  # variables of GitHub Actions
import subprocess  # git
from pathlib import Path  # files

REPOSITORY_URL = "https://github.com/artibex/3d-relief-anything"


def git_output(root: Path, *arguments: str) -> str:
    """Run a read-only git command.

    Args: root of the checkout; git arguments. Returns: stripped output;
    raises CalledProcessError when git fails.
    """
    completed = subprocess.run(  # noqa: S603 - fixed program, own arguments
        ["git", "-C", str(root), *arguments],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def tracked_files(root: Path) -> list[str]:
    """All tracked files. Args: root. Returns: sorted relative paths."""
    listing = git_output(root, "ls-files", "-z")
    return sorted(path for path in listing.split("\0") if path)


def read_text(root: Path, path: str) -> str:
    """Content of one file. Args: root; relative path. Returns: text."""
    return (root / path).read_text(encoding="utf-8", errors="replace")


def revision(root: Path) -> str:
    """Commit the documentation describes.

    Args: root. Returns: full commit id, from GitHub Actions or from git.
    """
    return os.environ.get("GITHUB_SHA") or git_output(root, "rev-parse", "HEAD")


def source_url(commit: str, path: str) -> str:
    """Link to a file on GitHub. Args: commit; relative path. Returns: URL."""
    return f"{REPOSITORY_URL}/blob/{commit}/{path}"

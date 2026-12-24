"""Names made from what a user typed, safe for files and downloads.

Usage: ``slug = slug_of("My Logo.png")`` gives "My_Logo". The web server and the
command line start their output file names with it.
"""
from __future__ import annotations

import re  # characters that may stay

SLUG_LENGTH = 40  # longer names are cut
FALLBACK_SLUG = "relief"  # for names with nothing usable


def slug_of(filename: str | None) -> str:
    """Reduce a user file name to a harmless download prefix.

    Args:
        filename: Name sent by the browser or given on the command line.

    Returns:
        ASCII letters, digits, "-" and "_" (at most 40), or "relief".
    """
    # Only the part after the last separator, without its suffix.
    base = re.split(r"[\\/]", filename or "")[-1].rsplit(".", 1)[0]
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_-")
    return cleaned[:SLUG_LENGTH] or FALLBACK_SLUG

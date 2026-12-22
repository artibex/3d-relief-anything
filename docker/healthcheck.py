"""Container health check without curl.

Usage: ``python healthcheck.py``; exit status 0 when the server answers.
"""
from __future__ import annotations

import os  # configured port
import sys  # exit status
import urllib.request  # HTTP from the standard library

TIMEOUT_SECONDS = 4  # below the timeout of HEALTHCHECK


def main() -> int:
    """Ask the local server for its health.

    Returns:
        0 when healthy, else 1.
    """
    port = os.environ.get("RELIEF_PORT", "8000")
    url = f"http://127.0.0.1:{int(port)}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as answer:  # noqa: S310
            return 0 if answer.status == 200 else 1
    except OSError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    # The exit status is what the engine reads.
    sys.exit(main())

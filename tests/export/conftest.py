"""Say loudly when slicer tests did not run, also in the summary of CI."""

from __future__ import annotations

import os  # running on GitHub Actions


def pytest_terminal_summary(terminalreporter) -> None:
    """Count the skipped slicer tests and name the reasons.

    Args: terminalreporter of pytest. Returns: nothing.
    """
    skipped = [
        report
        for report in terminalreporter.stats.get("skipped", [])
        if "slicer" in report.keywords
    ]
    if not skipped:
        return
    # The last part of the report is "Skipped: <reason>".
    reasons = sorted({r.longrepr[2].removeprefix("Skipped: ") for r in skipped})
    message = f"{len(skipped)} slicer tests NOT RUN: {'; '.join(reasons)}"
    terminalreporter.write_line(message, yellow=True)
    # An annotation shows on the run page without opening the log.
    if os.environ.get("GITHUB_ACTIONS") == "true":
        terminalreporter.write_line(f"::warning title=Tests not run::{message}")

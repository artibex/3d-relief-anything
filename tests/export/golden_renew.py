"""Rewrite the golden records of the output files (``make golden``).

Usage: ``uv run python tests/export/golden_renew.py``. Do this only for an
intended change of the output, read the diff and commit it with the change.
"""

from __future__ import annotations

import json  # golden records
import sys  # exit status
import tempfile  # build folder
from pathlib import Path  # records

from golden_cases import CASES, GOLDEN_DIR, golden_text, record_case
from golden_fingerprint import differences


def main() -> int:
    """Rewrite all records and report what changed beyond the tolerance.

    Args: none. Returns: exit status 0.
    """
    GOLDEN_DIR.mkdir(exist_ok=True)
    wanted = {f"{case.name}.json" for case in CASES}
    # Records of removed cases would never be checked again.
    for stale in GOLDEN_DIR.glob("*.json"):
        if stale.name not in wanted:
            stale.unlink()
    # One case at a time, each in a folder of its own.
    for case in CASES:
        target = GOLDEN_DIR / f"{case.name}.json"
        with tempfile.TemporaryDirectory() as folder:
            records = record_case(case, Path(folder))
        # A new case has no old record to compare with.
        old = json.loads(target.read_text()) if target.exists() else {}
        target.write_text(golden_text(records))
        # Compare as read back, tuples have become lists.
        changed = differences(old, json.loads(target.read_text()))
        # The count tells whether the change was as big as intended.
        print(f"{case.name}: {len(records)} records, {len(changed)} differences")
    return 0


if __name__ == "__main__":
    sys.exit(main())

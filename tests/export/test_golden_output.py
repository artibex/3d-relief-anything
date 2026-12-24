"""The written files equal the golden records within rounding.

A failure means the output changed. When that is intended, run ``make golden``
and commit the new records together with the change.
"""

from __future__ import annotations

import json  # golden records

import pytest
from golden_cases import CASES, GOLDEN_DIR, golden_text, record_case
from golden_fingerprint import differences

SHOWN_LINES = 25  # enough to see what kind of change it is


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_output_equals_the_golden_record(case, tmp_path):
    """Palette, file list, meshes and metadata of a fixed build."""
    golden = json.loads((GOLDEN_DIR / f"{case.name}.json").read_text())
    records = record_case(case, tmp_path)
    # The same trip through JSON turns tuples into lists.
    found = differences(golden, json.loads(golden_text(records)))
    hint = "\nIntended change? Run `make golden` and commit the records."
    assert not found, "\n".join(found[:SHOWN_LINES]) + hint


def test_every_record_belongs_to_a_case():
    """A renamed or removed case may not leave an unchecked record behind."""
    stored = {path.stem for path in GOLDEN_DIR.glob("*.json")}
    assert stored == {case.name for case in CASES}
    # An empty record would compare equal to a build that writes nothing.
    for path in GOLDEN_DIR.glob("*.json"):
        assert '.stl": {"mesh"' in path.read_text(), path.name

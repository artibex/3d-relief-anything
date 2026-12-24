"""Exact purge volumes for colours the measured tables hold."""
from __future__ import annotations

import pytest  # parameters

from relief_anything.export.flush import flush_matrix  # under test

# Black and a Bambu yellow, listed in both measured tables.
COLOURS = ["#000000", "#F4EE2A"]
NOZZLE_MM3 = 100  # filament left in the nozzle of the printer below


@pytest.mark.parametrize(
    ("dataset", "nozzles", "expected"),
    [
        # Single nozzle: table value plus the nozzle volume (450, 120).
        ("0", 1, ["0", "550", "220", "0"]),
        # Dual nozzle: the table holds the nozzle volume already, capped at 900.
        ("1", 2, ["0", "900", "150", "0"] * 2),
    ],
    ids=["single_nozzle", "dual_nozzle"],
)
def test_measured_volumes_are_taken_exactly(dataset, nozzles, expected):
    """R9: one cubic millimetre more or less must not pass."""
    settings = {
        "nozzle_flush_dataset": [dataset],
        "nozzle_volume": [str(NOZZLE_MM3)],
        "enable_long_retraction_when_cut": "0",
        "nozzle_diameter": ["0.4"] * nozzles,
    }
    assert flush_matrix(COLOURS, settings) == expected

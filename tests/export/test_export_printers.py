"""Printer catalogue, text safety and plate layout."""

# Public functions first, then the internals under test.
from __future__ import annotations

import pytest

# The public error type and functions.
from relief_anything.contracts import ReliefError
from relief_anything.export import check_fit, get_printer, list_printers
from relief_anything.export.catalogue import catalogue, get_spec
from relief_anything.export.layout import (
    place,
    plate_origin,
    require_placement,
    tower_size,
)

# Printer keys of the owner list.
from relief_anything.export.naming import safe_name, xml_attribute

BAMBU_IDS = ["p2s", "p1s", "p1p", "x1c", "x1e", "a1", "a1mini", "h2d"]


def test_catalogue_lists_bambu_and_other_printers_with_custom_last():
    """The owner's printer list is complete and every entry names its source."""
    ids = [printer.printer_id for printer in list_printers()]
    assert ids[0] == "bambu_p2s"
    assert ids[-1] == "custom"
    # Bambu, Prusa and the other vendors are present.
    assert {f"bambu_{key}" for key in BAMBU_IDS} <= set(ids)
    assert {"prusa_mk4s", "prusa_mk3s", "prusa_coreone", "prusa_xl"} <= set(ids)
    # No id appears twice and every bed size has a source.
    assert {"creality_k1", "elegoo_neptune4", "elegoo_centauricarbon"} <= set(ids)
    assert len(ids) == len(set(ids))
    assert all(spec.source for spec in catalogue().values())


def test_only_bambu_printers_claim_a_complete_project():
    """has_full_project is true exactly where print settings are written."""
    full = {p.printer_id for p in list_printers() if p.has_full_project}
    assert full == {f"bambu_{key}" for key in BAMBU_IDS}


def test_custom_printer_takes_the_requested_bed():
    """A free bed size is used and survives the round trip to the spec."""
    printer = get_printer("custom", (311.0, 207.5))
    assert printer.bed_mm == (311.0, 207.5)
    # Catalogue printers ignore a requested bed.
    assert get_spec(printer).info.bed_mm == (311.0, 207.5)
    assert get_printer("bambu_a1", (10, 10)).bed_mm == (256.0, 256.0)


@pytest.mark.parametrize("bed", [(10, 200), (float("nan"), 200), (200, 5000), (1,)])
def test_custom_bed_outside_limits_is_refused(bed):
    """Nonsense bed sizes raise a translated error code."""
    with pytest.raises(ReliefError) as error:
        get_printer("custom", bed)
    assert error.value.code == "invalid_bed_size"


def test_unknown_printer_is_refused():
    """A foreign id is not silently replaced by a default."""
    with pytest.raises(ReliefError) as error:
        get_printer("bambu_z9")
    assert error.value.code == "unknown_printer"


def test_fit_counts_the_prime_tower():
    """A size that fits alone can be too big once the tower is added."""
    a1mini = get_printer("bambu_a1mini")
    prusa = get_printer("prusa_mk4s")
    assert check_fit(prusa, (200.0, 180.0), "swap", 4)  # M600: no tower
    assert not check_fit(prusa, (200.0, 180.0), "parts", 4)  # MMU tower
    assert check_fit(a1mini, (170.0, 100.0), "swap", 4)
    assert not check_fit(a1mini, (170.0, 140.0), "swap", 4)
    # The parts tower grows with the filament count.
    assert check_fit(a1mini, (100.0, 120.0), "parts", 2)
    assert not check_fit(a1mini, (115.0, 120.0), "parts", 8)


def test_too_large_model_reports_the_largest_size():
    """The detail names a size that really fits."""
    spec = get_spec(get_printer("bambu_a1mini"))
    with pytest.raises(ReliefError) as error:
        # Twice as wide as deep, far too large.
        require_placement(spec, (400.0, 200.0), "swap", 3)
    assert error.value.code == "plate_too_small"
    # Read the two numbers of the detail text.
    width, depth = (float(x) for x in error.value.detail.split(":")[1].split()[::2])
    require_placement(spec, (width, depth), "swap", 3)
    assert width / depth == pytest.approx(2.0, abs=0.05)
    assert width > 150


def _overlaps(first: tuple, second: tuple) -> bool:
    """Whether two (x0, y0, x1, y1) boxes overlap."""
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )


@pytest.mark.parametrize("printer_id", [p.printer_id for p in list_printers()])
def test_placements_stay_on_the_bed_and_clear_of_the_tower(printer_id):
    """For many shapes: model and tower inside the bed, apart, off blocked areas."""
    spec = get_spec(get_printer(printer_id))
    bed_x, bed_y = spec.info.bed_mm
    # Rectangle of the usable bed.
    low_x, low_y = spec.origin_mm
    bed = (low_x, low_y, low_x + bed_x, low_y + bed_y)
    placed = 0
    # A grid of sizes up to beyond the largest bed.
    for width in range(30, 421, 15):
        for depth in range(30, 421, 15):
            for variant, count in (("swap", 8), ("parts", 2), ("parts", 8)):
                tower = tower_size(spec, variant, count)
                found = place(spec, (width, depth), tower)
                # Sizes that do not fit are simply skipped.
                if found is None:
                    continue
                # Count, so an always failing layout cannot pass.
                placed += 1
                model = (*found.model, found.model[0] + width, found.model[1] + depth)
                # The model stays on the bed.
                assert model[0] >= bed[0] and model[1] >= bed[1]
                assert model[2] <= bed[2] and model[3] <= bed[3]
                if found.tower is None:
                    continue
                # Tower rectangle must be free and on the bed.
                reserved = (
                    *found.tower,
                    found.tower[0] + tower[0],
                    found.tower[1] + tower[1],
                )
                # Tower and model never share space.
                assert not _overlaps(model, reserved), (width, depth, variant)
                assert reserved[2] <= bed[2] and reserved[3] <= bed[3]
                blocked = (0, 0, *spec.exclude_mm)
                # The cutter corner of X1 and P1 stays free.
                assert not _overlaps(reserved, blocked)
                assert not _overlaps(model, blocked)
    assert placed > 100


def test_plate_grid_follows_bambu_studio():
    """Three plates use two columns, 1.2 plate sizes apart, rows downwards."""
    spec = get_spec(get_printer("bambu_p2s"))
    # Grid offsets of a three plate project.
    origins = [plate_origin(index, 3, spec) for index in range(3)]
    assert origins[0] == (0, 0)
    assert origins[1] == pytest.approx((307.2, 0))
    assert origins[2] == pytest.approx((0, -307.2))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Wäppen Köln", "Waeppen_Koeln"),
        ("../../etc/passwd", "etc_passwd"),
        ('a<b>"c&d', "a_b_c_d"),
        ("", "relief"),
        ("日本", "relief"),
        ("...", "relief"),
    ],
)
def test_safe_name(text, expected):
    """File names are ASCII, without path parts and never empty."""
    assert safe_name(text) == expected


def test_safe_name_is_bounded():
    """Very long names are cut."""
    assert len(safe_name("x" * 500)) == 60


def test_xml_attribute_escapes_markup_and_drops_control_characters():
    """No user text can break out of an attribute."""
    quoted = xml_attribute('a"<b>&\x00\x0b')
    assert "<" not in quoted and "\x00" not in quoted and "\x0b" not in quoted
    assert "&lt;b&gt;&amp;" in quoted

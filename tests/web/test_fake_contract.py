"""The fakes of the web tests behave like the real packages they stand for."""
from __future__ import annotations

import inspect  # signatures

import fake_engine  # the doubles, on the path since conftest
import fake_export
import fake_photo_ai
import pytest  # parametrised cases

from relief_anything import engine, export, photo_ai
from relief_anything.contracts import (
    AnalyzeOptions,
    ReliefError,
    ReliefRequest,
)

# Codes are read from the sources, not listed by hand.
from .source_codes import (
    FAKE_FOLDER,
    PACKAGE,
    error_codes,
    python_files,
    warning_codes,
)

FUNCTIONS = [
    *((fake_engine, engine, name) for name in (
        "analyze_image", "render_preview", "preview_surface", "build_variant")),
    *((fake_export, export, name) for name in (
        "list_printers", "get_printer", "check_fit", "write_variant")),
    *((fake_photo_ai, photo_ai, name) for name in ("available", "cut_out")),
]


@pytest.mark.parametrize(("fake", "real", "name"), FUNCTIONS)
def test_fake_functions_take_the_same_arguments(fake, real, name):
    """A call that works with the fake works with the real package."""
    fake_names = list(inspect.signature(getattr(fake, name)).parameters)
    assert fake_names == list(inspect.signature(getattr(real, name)).parameters)


def test_fakes_know_only_real_codes():
    """No test can rely on a code the application never sends."""
    real, fakes = python_files(PACKAGE), python_files(FAKE_FOLDER)
    # An empty result would make the comparison pass for nothing.
    assert error_codes(fakes) and warning_codes(fakes)
    assert error_codes(fakes) - error_codes(real) == set()
    assert warning_codes(fakes) - warning_codes(real) == set()


def test_notes_of_the_fake_engine_are_real_codes(logo_path):
    """Checked by running it, whatever way the fake writes them."""
    palette = fake_engine.analyze_image(logo_path, AnalyzeOptions()).palette
    # A rim makes the preview report a note.
    request = ReliefRequest(palette, frame_mm=2.0, long_sides_mm=(40.0,))
    preview = fake_engine.preview_surface(logo_path, request, "swap")
    model = fake_engine.build_variant(logo_path, request, "swap", lambda *_: None)
    # Both kinds of answers must have said something.
    produced = {*preview.notes, *model.notes}
    assert produced and produced <= warning_codes(python_files(PACKAGE))


def test_fake_printers_are_entries_of_the_catalogue():
    """Ids, beds, heights and names match the real printers."""
    for printer in fake_export.list_printers():
        assert printer == export.get_printer(printer.printer_id)
    assert fake_export.list_printers()[-1].printer_id == "custom"


def looked_up(module, printer_id: str, bed_mm):
    """The printer, or the code of the refusal."""
    try:
        return module.get_printer(printer_id, bed_mm)
    except ReliefError as error:
        return error.code


@pytest.mark.parametrize(
    ("printer_id", "bed_mm"),
    [
        ("custom", None),  # the real export uses its default bed
        ("custom", (300, 200)),
        ("custom", (10, 10)),
        ("bambu_p2s", (10, 10)),  # ignored for catalogue printers
        ("no_such_printer", None),
    ],
)
def test_fake_and_real_printer_lookup_agree(printer_id, bed_mm):
    """Also for the own printer without a bed size."""
    fake = looked_up(fake_export, printer_id, bed_mm)
    assert fake == looked_up(export, printer_id, bed_mm)

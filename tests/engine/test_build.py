"""Meshes of all variants: printable, correct colours, correct heights."""
import numpy as np
import pytest
import shapely

# drawing helpers and probes
from engine_helpers import (
    BLUE,
    GOLD,
    RED,
    WHITE,
    build,
    colour_at,
    filament_at_height,
    palette_of,
    request_for,
    save,
    section,
)
from mesh_checks import (
    body_count,
    largest_overlap,
    mesh_problems,
    total_volume,
)
from PIL import Image, ImageDraw

from relief_anything import engine

# expected failures carry codes
from relief_anything.contracts import ReliefError

VARIANTS = ("two", "swap", "parts")


def assert_printable(model) -> None:
    """Acceptance checks of every plate.

    Args:
        model: VariantModel.

    Returns:
        None.
    """
    for plate in model.plates:
        for part in plate.parts:
            assert mesh_problems(part) == [], (model.variant, part.name)
        # bodies of different colours must not overlap
        if model.variant == "parts":
            assert largest_overlap(plate.parts) < 0.02
        else:
            assert len(plate.parts) == 1
            assert body_count(plate.parts[0]) == 1


def on_grid(value: float, first: float, layer: float) -> bool:
    """True if a height is the first layer plus whole layers.

    Args:
        value: Height.
        first: First layer.
        layer: Layer height.

    Returns:
        bool.
    """
    steps = (value - first) / layer  # must be a whole number
    return abs(steps - round(steps)) < 1e-3


def flat_heights(part) -> list:
    """Heights of the horizontal upward surfaces with a real area.

    Args:
        part: MeshPart.

    Returns:
        Sorted list of z values covering more than 1 mm^2.
    """
    corner = part.vertices[part.faces]  # (M, 3, 3)
    normal = np.cross(corner[:, 1] - corner[:, 0], corner[:, 2] - corner[:, 0])
    flat = (np.ptp(corner[:, :, 2], axis=1) < 1e-5) & (normal[:, 2] > 0)
    heights = np.round(corner[flat, 0, 2], 3)  # group equal levels
    areas = np.linalg.norm(normal[flat], axis=1) / 2  # triangle areas
    return [float(z) for z in np.unique(heights)
            if areas[heights == z].sum() > 1.0]


def badge_point(x_percent: float, y_percent: float,
                long_mm: float = 60.0, margin: float = 4.0) -> tuple:
    """Model position of a point of the badge drawing.

    Args:
        x_percent: Position in the drawing, percent from the left.
        y_percent: Percent from the top.
        long_mm: Plate size.
        margin: Base margin.

    Returns:
        (x, y) in mm. The disc spans 5..95 percent of the drawing.
    """
    scale = (long_mm - 2 * margin) / 90.0  # mm per percent
    return (margin + (x_percent - 5) * scale,
            margin + (95 - y_percent) * scale)


@pytest.fixture(scope="module")
def badge_models(badge_png) -> dict:
    """All three variants of the logo, built once.

    Args:
        badge_png: Logo path.

    Returns:
        Variant id to (model, request).
    """
    return {variant: build(badge_png, variant) for variant in VARIANTS}


@pytest.mark.parametrize("variant", VARIANTS)
def test_badge_meshes_are_printable(badge_models, variant):
    """Watertight, one body, no overlap. Args: badge_models, variant."""
    model, request = badge_models[variant]
    assert_printable(model)
    plate = model.plates[0]
    # the plate is named after its size
    assert plate.title == "60 mm"
    assert max(plate.size_mm[:2]) == pytest.approx(60.0, abs=0.4)
    low = np.min([p.vertices.min(axis=0) for p in plate.parts], axis=0)
    assert low == pytest.approx((0, 0, 0), abs=0.05)
    # parts may use coarser layers than colour bands
    assert model.first_layer_mm == 0.2
    assert model.layer_mm == (0.2 if variant == "parts" else 0.12)


@pytest.mark.parametrize("variant", VARIANTS)
def test_badge_shows_the_right_colours(badge_models, variant):
    """Top view at known points of the drawing. Args: badge_models, variant."""
    model, request = badge_models[variant]
    by_source = {c.source_rgb: c for c in request.palette}
    hex_of = {name: min(by_source.values(), key=lambda c: sum(
        abs(a - b) for a, b in zip(c.source_rgb, rgb, strict=True)))
        for name, rgb in (("red", RED), ("blue", BLUE),
                          ("black", (10, 10, 12)))}
    # one probe inside each drawn colour
    probes = {"red": (50, 45), "blue": (50, 16), "black": (50, 7)}
    for name, point in probes.items():
        colour = hex_of[name]
        if variant == "two":  # only two filaments
            group = colour.two_colour_group
            expected = model.filaments[0 if group == "base" else 1].hex
        else:
            expected = colour.filament_hex
        assert colour_at(model, *badge_point(*point)) == expected, name
    # the margin follows the disc, corners stay free
    assert colour_at(model, 1.0, 1.0) == "", "outside the round outline"


def test_thin_line_is_widened_to_the_minimum(badge_models):
    """The 0.5 percent line (0.29 mm) gets a printable width.

    Args:
        badge_models: Built variants.
    """
    model, request = badge_models["swap"]
    black = model.filaments[0].hex
    x, y = badge_point(75, 75)  # right end, below the red square
    column = [colour_at(model, x, float(value)) == black
              for value in np.arange(y - 0.8, y + 0.8, 0.02)]
    width = sum(column) * 0.02
    assert 0.40 <= width <= 0.80, width


@pytest.mark.parametrize("variant", ["two", "swap"])
def test_cross_sections_are_single_coloured_bands(badge_models, variant):
    """Each height band belongs to one filament and nests in the one below.

    Args:
        badge_models: Built variants.
        variant: Layer variant.
    """
    model, request = badge_models[variant]
    part = model.plates[0].parts[0]
    heights = flat_heights(part)
    # tops sit on the printable layer grid
    assert heights and all(on_grid(z, 0.2, 0.12) for z in heights), heights
    assert [c.filament_index for c in model.colour_changes] == list(
        range(1, len(model.filaments)))
    previous = None
    bottom = 0.0
    for top in heights:
        middle = section(part, (bottom + top) / 2)
        if previous is not None:  # nothing hangs over the band below
            assert middle.difference(previous.buffer(0.01)).area < 0.5
        layers = np.arange(bottom + 0.2 if bottom == 0 else bottom + 0.12,
                           top + 1e-6, 0.12)
        assert len({filament_at_height(model, z - 0.01)
                    for z in layers}) == 1, "one colour per band"
        previous, bottom = middle, top


def test_colour_changes_start_each_band(badge_models):
    """print_z is the top of the first layer of the new colour.

    Args:
        badge_models: Built variants.
    """
    model, _ = badge_models["swap"]
    heights = flat_heights(model.plates[0].parts[0])
    assert heights[0] == pytest.approx(2.0)
    # bands and changes come in the same order
    for change, band_start in zip(model.colour_changes, heights, strict=False):
        assert change.print_z_mm == pytest.approx(band_start + 0.12)
    assert badge_models["parts"][0].colour_changes == ()


def test_parts_equal_the_layer_solid(badge_png):
    """Bodies per colour fill the same volume as one stacked body.

    Args:
        badge_png: Logo.
    """
    common = {"parts_layer_mm": 0.12, "texture_mm": 0.0}
    layered, request = build(badge_png, "swap", **common)
    split, _ = build(badge_png, "parts", **common)
    # one body for every palette colour
    assert len(split.plates[0].parts) == len(request.palette)
    assert sorted(p.filament_index for p in split.plates[0].parts) == [0, 1, 2]
    assert total_volume(split.plates[0].parts) == pytest.approx(
        total_volume(layered.plates[0].parts), rel=2e-4)


def test_user_order_and_filaments_are_respected(badge_png):
    """Reversed height order and edited colours. Args: badge_png."""
    palette = list(palette_of(badge_png))[::-1]
    edited = tuple(
        type(c)(c.source_rgb, colour, c.area_share, c.two_colour_group)
        for c, colour in zip(palette, ("#FFFF00", "#202020", "#FFFFFF"),
                             strict=True))
    model, _ = build(badge_png, "swap", palette=edited, texture_mm=0.0)
    # edited colours must not break the geometry
    assert_printable(model)
    assert [f.hex for f in model.filaments] == [c.filament_hex for c in edited]
    heights = flat_heights(model.plates[0].parts[0])
    # dark over yellow: 0.6 mm; white over dark: at least 1.2 mm
    assert heights[1] - heights[0] == pytest.approx(0.6)
    assert heights[2] - heights[1] >= 1.2 - 1e-6


def test_ring_keeps_its_hole(ring_png):
    """A transparent hole stays a hole, smaller by the margin.

    Args:
        ring_png: Ring image.
    """
    model, _ = build(ring_png, "swap")
    assert_printable(model)
    part = model.plates[0].parts[0]
    # slice through the base plate
    base = section(part, 1.0)
    assert len(list(base.interiors)) == 1
    assert colour_at(model, 30.0, 30.0) == "", "centre is empty"
    assert colour_at(model, 30.0, 8.0) != ""


@pytest.mark.parametrize("variant", VARIANTS)
def test_separate_letters_become_one_object(letters_png, variant):
    """Letters farther apart than the margin get bridges.

    Args:
        letters_png: Lettering.
        variant: Variant id.
    """
    model, _ = build(letters_png, variant, long_sides_mm=(90.0,))
    assert "parts_bridged" in model.notes
    assert_printable(model)
    # the first part is the base plate
    base = model.plates[0].parts[0]
    if variant == "parts":
        assert body_count(base) == 1, "the base plate holds everything"
    assert len(shapely.get_parts(section(base, 1.0))) == 1


def test_diagonal_pixel_contact_stays_watertight(tmp_path):
    """Checkerboard squares touch only at corners. Args: tmp_path."""
    image = Image.new("RGB", (80, 80), WHITE)
    draw = ImageDraw.Draw(image)
    for row in range(4):
        # squares of one diagonal parity
        for column in range(4):
            if (row + column) % 2 == 0:
                left, top = 8 + column * 16, 8 + row * 16
                draw.rectangle((left, top, left + 15, top + 15), fill=RED)
    # stored losslessly, contacts stay exact
    path = save(image, tmp_path, "check.png")
    for variant in ("swap", "parts"):
        model, _ = build(path, variant, margin_mm=0.0, long_sides_mm=(40.0,))
        assert_printable(model)


def test_one_pixel_lines_become_printable(tmp_path):
    """Hair lines of a large drawing survive and are widened.

    Args:
        tmp_path: Folder.
    """
    image = Image.new("RGB", (800, 500), WHITE)
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 760, 460), outline=(0, 0, 0), width=30)
    # the hair line across the frame
    draw.line((100, 250, 700, 250), fill=(0, 0, 0), width=1)
    path = save(image, tmp_path, "hair.png")
    model, _ = build(path, "swap")
    assert_printable(model)
    # base filament is the ink colour
    black = model.filaments[0].hex
    scale = (60 - 8) / 721  # mm per pixel
    middle = 4 + (460 - 250) * scale
    hits = [colour_at(model, 30.0, float(v)) == black
            for v in np.arange(middle - 1, middle + 1, 0.02)]
    assert 0.38 <= sum(hits) * 0.02 <= 0.8, sum(hits) * 0.02


@pytest.mark.parametrize("shape", ["rectangle", "rounded", "circle"])
def test_backing_shapes_and_frame(badge_png, shape):
    """Plate shapes have the requested size and a raised rim.

    Args:
        badge_png: Logo.
        shape: Outline shape.
    """
    model, _ = build(badge_png, "swap", outline=shape, frame_mm=3.0,
                     margin_mm=2.0, texture_mm=0.0)
    assert_printable(model)
    width, depth, height = model.plates[0].size_mm
    # the requested size is the long side
    assert max(width, depth) == pytest.approx(60.0, abs=0.4)
    top = model.filaments[-1].hex
    assert colour_at(model, 1.5, depth / 2) == top, "rim on the left edge"
    assert colour_at(model, 3.8, depth / 2) != top, "margin inside the rim"
    # only a sharp rectangle fills its corner
    corner = colour_at(model, 0.6, 0.6)
    assert (corner == top) == (shape == "rectangle")


def test_extreme_aspect_ratio(tmp_path):
    """A banner 20:1 keeps its proportions. Args: tmp_path."""
    image = Image.new("RGB", (1200, 60), (0, 0, 0))
    ImageDraw.Draw(image).rectangle((100, 15, 1100, 45), fill=GOLD)
    path = save(image, tmp_path, "banner.png")
    # keep the black ground as the plate
    model, _ = build(path, "swap", outline="rectangle", background="keep",
                     long_sides_mm=(100.0,))
    assert_printable(model)
    width, depth, _ = model.plates[0].size_mm
    assert width == pytest.approx(100.0, abs=0.4)
    # height follows the 20:1 banner
    assert depth == pytest.approx(12.6, abs=1.0)


def test_svg_input_builds(tmp_path):
    """A vector file goes through the whole pipeline. Args: tmp_path."""
    path = tmp_path / "sign.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<circle cx="50" cy="50" r="48" fill="#b01020"/>'
        '<rect x="20" y="40" width="60" height="20" fill="#ffffff"/></svg>')
    model, _ = build(path, "parts")
    # the vector file gives clean meshes
    assert_printable(model)
    assert colour_at(model, 30.0, 30.0) == "#FFFFFF"
    assert colour_at(model, 30.0, 48.0) == "#B01020"


def test_several_sizes_give_several_plates(badge_png):
    """One plate per size, shared filaments and changes. Args: badge_png."""
    model, _ = build(badge_png, "swap", long_sides_mm=(40.0, 70.0))
    assert [plate.title for plate in model.plates] == ["40 mm", "70 mm"]
    assert_printable(model)
    # second plate has the second size
    assert model.plates[1].size_mm[0] == pytest.approx(70.0, abs=0.4)
    assert model.plates[0].size_mm[2] == pytest.approx(
        model.plates[1].size_mm[2], abs=0.01)


def test_texture_only_on_shaded_top_colour(tmp_path, badge_png):
    """Flat art stays flat; a gradient gets relief inside its band.

    Args:
        tmp_path: Folder.
        badge_png: Flat logo.
    """
    flat, _ = build(badge_png, "swap")
    heights = flat_heights(flat.plates[0].parts[0])
    assert flat.plates[0].size_mm[2] == pytest.approx(heights[-1], abs=1e-3)
    # brightness ramp like a curved metal surface
    ramp = np.linspace(0, 1, 500)[None, :, None]
    dark, light = np.array((150, 105, 30)), np.array((250, 215, 130))
    shaded = (dark + ramp * (light - dark)).repeat(300, axis=0)
    image = Image.new("RGB", (700, 500), (0, 0, 0))
    # shaded block on a black ground
    image.paste(Image.fromarray(shaded.astype(np.uint8)), (100, 100))
    path = save(image, tmp_path, "metal.png")
    model, _ = build(path, "swap", background="keep", outline="rectangle")
    assert_printable(model)
    # the single body of the layer variant
    part = model.plates[0].parts[0]
    flat_top = 2.0 + 0.6  # black base, then the gold band
    peak = float(part.vertices[:, 2].max())
    assert flat_top + 0.4 < peak <= flat_top + 0.61, "additive, bounded"
    low = part.vertices[part.vertices[:, 2] > 2.001]
    assert low[:, 2].min() >= flat_top - 1e-3, "never below the band start"
    # same plate with the texture switched off
    smooth, _ = build(path, "swap", background="keep", outline="rectangle",
                      texture_mm=0.0)
    assert smooth.plates[0].size_mm[2] == pytest.approx(flat_top, abs=1e-3)


@pytest.mark.parametrize("changes", [
    {"long_sides_mm": (5.0,)}, {"margin_mm": 40.0}, {"layer_mm": 0.0},
    {"long_sides_mm": ()}, {"outline": "star"}])
def test_bad_requests_are_refused(badge_png, changes):
    """Impossible numbers fail with a code. Args: badge_png, changes."""
    request = request_for(badge_png, **changes)
    with pytest.raises(ReliefError) as raised:
        engine.build_variant(badge_png, request, "swap", lambda *a: None)
    # the web layer translates either code
    assert raised.value.code in ("invalid_request", "size_too_small")


def test_progress_is_reported_in_order(badge_png):
    """Fractions rise from 0 to 1. Args: badge_png."""
    seen = []
    engine.build_variant(
        badge_png, request_for(badge_png, long_sides_mm=(30.0,)), "two",
        lambda fraction, step: seen.append((fraction, step)))
    fractions = [fraction for fraction, _ in seen]
    # a progress bar never jumps back
    assert fractions == sorted(fractions) and fractions[-1] == 1.0
    assert [step for _, step in seen][-1] == "done"


@pytest.mark.parametrize(("variant", "sizes"), [
    ("swap", (35.0, 45.0)),  # plates in separate processes
    ("parts", (45.0,)),  # one plate, parts on threads
])
def test_result_does_not_depend_on_workers(badge_png, variant, sizes):
    """One core and several give identical meshes. Args: see parameters."""
    one, _ = build(badge_png, variant, workers=1, long_sides_mm=sizes)
    many, _ = build(badge_png, variant, workers=4, long_sides_mm=sizes)
    # heights and warnings match
    assert one.colour_changes == many.colour_changes
    assert one.notes == many.notes
    for plate_one, plate_many in zip(one.plates, many.plates, strict=True):
        for first, second in zip(plate_one.parts, plate_many.parts,
                                 strict=True):
            # bit for bit the same geometry
            assert np.array_equal(first.vertices, second.vertices)
            assert np.array_equal(first.faces, second.faces)


def test_white_on_white_with_outline(tmp_path):
    """A white shield drawn by its dark outline is printable.

    Args:
        tmp_path: Folder.
    """
    image = Image.new("RGB", (400, 400), WHITE)
    draw = ImageDraw.Draw(image)
    draw.ellipse((40, 40, 360, 360), outline=(20, 20, 20), width=12)
    # paper coloured disc inside a dark ring
    path = save(image, tmp_path, "ww.png")
    model, _ = build(path, "swap")
    assert_printable(model)
    assert colour_at(model, 30.0, 30.0) == "#FFFFFF"


@pytest.mark.parametrize("variant", VARIANTS)
def test_photo_builds(photo_png, variant):
    """Photo mode yields printable meshes. Args: photo_png, variant."""
    model, _ = build(photo_png, variant, long_sides_mm=(50.0,))
    assert_printable(model)

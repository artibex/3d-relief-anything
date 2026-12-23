"""Slider controlled band thickness and texture height."""
# copies of a request with one bad value
from dataclasses import replace

import numpy as np
import pytest

# shared drawings and requests
from engine_helpers import BLACK, build, request_for, save
from PIL import Image

# public API, data types and the height rules
from relief_anything import engine
from relief_anything.contracts import PaletteColour, ReliefError, ReliefRequest
from relief_anything.engine.levels import band_layers, colour_scheme, height_plan

LAYER, FIRST = 0.12, 0.2  # layer grid of the default request


def on_grid(height: float) -> bool:
    """Whether a height is a layer boundary.

    Args:
        height: Height in mm.

    Returns:
        True for first layer plus whole layers.
    """
    layers = (height - FIRST) / LAYER
    return abs(layers - round(layers)) < 1e-4


def grey_palette() -> tuple:
    """Black, red and white, bottom to top. Returns: PaletteColour tuple."""
    return tuple(
        PaletteColour(rgb, code, 0.3, side) for rgb, code, side in (
            (BLACK, "#000000", "base"), ((200, 30, 40), "#C12E1F", "relief"),
            ((255, 255, 255), "#FFFFFF", "relief")))


def test_scaled_bands_are_rounded_up_to_whole_layers():
    """0.6 mm times 1.5 are 7.5 layers, printed as 8."""
    assert band_layers("#000000", "#FFFFFF", LAYER, 1.5) == 8
    assert band_layers("#FFFFFF", "#000000", LAYER, 3.0) == 30


@pytest.mark.parametrize("scale", [1.0, 1.3, 3.0])
def test_plan_scales_bands_but_not_the_recess(scale):
    """Floor and changes follow the scale, the groove keeps its depth.

    Args:
        scale: Relief factor.
    """
    request = ReliefRequest(grey_palette(), relief_scale=scale)
    # engraved=True adds the recess level
    scheme = colour_scheme(request.palette, "swap")
    plan = height_plan(scheme, (0, 1, 2), True, request, LAYER)
    assert all(on_grid(top) for top in plan.tops)
    # four levels: base, red, recess floor and the flat white top
    base, red, floor, top = plan.tops
    # band thickness in layers, independent of the float grid
    assert round((red - base) / LAYER) == band_layers(
        "#C12E1F", "#000000", LAYER, scale)
    assert round((floor - red) / LAYER) == band_layers(
        "#FFFFFF", "#C12E1F", LAYER, scale)
    assert top - floor == pytest.approx(3 * LAYER), "recess depth"
    assert base == pytest.approx(2.0, abs=LAYER)
    # one change at the first layer of each new colour
    assert [change.print_z_mm for change in plan.colour_changes] == (
        pytest.approx([base + LAYER, red + LAYER]))


@pytest.mark.parametrize("variant", ["swap", "parts"])
def test_relief_scale_raises_the_built_model(badge_png, variant):
    """Higher bands, same base plate and colours.

    Args:
        badge_png: Flat logo.
        variant: Variant id.
    """
    plain, _ = build(badge_png, variant, texture_mm=0.0)
    tall, _ = build(badge_png, variant, texture_mm=0.0, relief_scale=2.0)
    # footprints are equal, only the height may differ
    low, high = plain.plates[0].size_mm, tall.plates[0].size_mm
    assert high[:2] == pytest.approx(low[:2], abs=0.01)
    # the part above the base plate is about twice as thick
    assert high[2] - 2.0 == pytest.approx(2 * (low[2] - 2.0), abs=0.25)
    assert tall.filaments == plain.filaments
    assert len(tall.colour_changes) == len(plain.colour_changes)


@pytest.mark.parametrize("height", [0.0, 0.3, 1.5])
def test_texture_height_follows_the_slider(tmp_path, height):
    """The shading relief reaches exactly the wanted height.

    Args:
        tmp_path: Folder.
        height: Texture height in mm.
    """
    ramp = np.linspace(0, 1, 500)[None, :, None]  # curved metal
    dark, light = np.array((150, 105, 30)), np.array((250, 215, 130))
    shaded = (dark + ramp * (light - dark)).repeat(300, axis=0)
    # a black ground becomes the base plate
    image = Image.new("RGB", (700, 500), (0, 0, 0))
    image.paste(Image.fromarray(shaded.astype(np.uint8)), (100, 100))
    path = save(image, tmp_path, "metal.png")
    model, _ = build(path, "swap", background="keep", outline="rectangle",
                     texture_mm=height)
    flat_top = 2.0 + 0.6  # black base, then the gold band
    peak = float(model.plates[0].parts[0].vertices[:, 2].max())
    assert peak == pytest.approx(flat_top + height, abs=0.02)


@pytest.mark.parametrize("changes", [
    {"relief_scale": 0.9}, {"relief_scale": 3.1}, {"texture_mm": -0.1},
    {"texture_mm": 1.6}, {"relief_scale": float("nan")}])
def test_slider_values_outside_the_range_are_refused(badge_png, changes):
    """Both sliders are validated.

    Args:
        badge_png: Flat logo.
        changes: Bad request field.
    """
    request = replace(request_for(badge_png), **changes)
    # the preview validates like the build
    with pytest.raises(ReliefError) as raised:
        engine.render_preview(badge_png, request, "swap")
    assert raised.value.code == "invalid_request"

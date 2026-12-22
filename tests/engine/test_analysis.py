"""Automatic palette, background, mode and two-colour suggestion."""
import numpy as np
import pytest
from engine_helpers import (
    BLACK,
    BLUE,
    GOLD,
    GREEN,
    RED,
    WHITE,
    badge,
    palette_of,
    save,
)

# drawing tools for the test pictures
from PIL import Image, ImageDraw

from relief_anything import engine
from relief_anything.contracts import AnalyzeOptions, ReliefError


def nearest_distance(palette, rgb) -> float:
    """How close the palette comes to a drawn colour.

    Args:
        palette: PaletteColour tuple.
        rgb: Drawn colour.

    Returns:
        Largest channel difference of the best entry.
    """
    return min(max(abs(a - b) for a, b in zip(c.source_rgb, rgb, strict=True))
               for c in palette)


def assert_colours(palette, *expected, tolerance=14) -> None:
    """The palette is exactly the drawn set of colours.

    Args:
        palette: PaletteColour tuple.
        expected: Drawn colours.
        tolerance: Channel tolerance.

    Returns:
        None.
    """
    found = [c.source_rgb for c in palette]
    assert len(found) == len(expected), found
    for rgb in expected:
        # every drawn colour has its own entry
        assert nearest_distance(palette, rgb) <= tolerance, (rgb, found)


def test_flat_logo_has_no_fringe_colours(badge_png):
    """Anti-aliasing must not add colours. Args: badge_png."""
    result = engine.analyze_image(badge_png, AnalyzeOptions())
    assert result.mode == "flat" and result.background_removed
    assert (result.width_px, result.height_px) == (600, 600)
    # exactly the three drawn inks
    assert_colours(result.palette, BLACK, BLUE, RED)
    assert result.palette[0].source_rgb == min(
        (c.source_rgb for c in result.palette), key=sum), "black is the base"
    assert sum(c.area_share for c in result.palette) == pytest.approx(1.0)


def test_noisy_jpeg_gives_the_same_colours(noisy_jpg):
    """Grain and compression are not colours. Args: noisy_jpg."""
    assert_colours(palette_of(noisy_jpg), BLACK, BLUE, RED, tolerance=18)


def test_small_accent_survives(tmp_path):
    """A red tongue of 0.3 percent stays a colour. Args: tmp_path."""
    image = Image.new("RGB", (800, 800), WHITE)
    draw = ImageDraw.Draw(image)
    draw.ellipse((50, 50, 750, 750), fill=BLACK)
    # large areas first, the accent comes last
    draw.ellipse((250, 250, 550, 550), fill=GOLD)
    draw.rectangle((380, 440, 420, 480), fill=RED)  # about 0.4 percent
    assert_colours(palette_of(save(image, tmp_path, "a.png")),
                   BLACK, GOLD, RED)


def test_gradient_shading_is_one_colour(tmp_path):
    """A shaded surface merges, the flat ring around it stays apart.

    Args:
        tmp_path: Folder.
    """
    ramp = np.linspace(0, 1, 400)[None, :, None]
    dark, light = np.array((150, 105, 30)), np.array((250, 215, 130))
    shaded = (dark + ramp * (light - dark)).repeat(400, axis=0)
    # shaded square on a flat black ground
    image = Image.new("RGB", (600, 600), BLACK)
    image.paste(Image.fromarray(shaded.astype(np.uint8)), (100, 100))
    palette = palette_of(save(image, tmp_path, "g.png"), background="keep")
    assert len(palette) == 2, [c.source_rgb for c in palette]


def test_two_tone_blues_stay_two_colours(tmp_path):
    """Flat art with two shades of one hue is not merged. Args: tmp_path."""
    image = Image.new("RGB", (500, 500), WHITE)
    draw = ImageDraw.Draw(image)
    draw.ellipse((20, 20, 480, 480), fill=(90, 170, 230))
    # dark block on light disc, same hue
    draw.rectangle((150, 200, 350, 300), fill=(10, 40, 110))
    assert_colours(palette_of(save(image, tmp_path, "b.png")),
                   (90, 170, 230), (10, 40, 110))


def test_white_inside_white_background_stays(tmp_path):
    """Enclosed background colour is part of the motif. Args: tmp_path."""
    image = Image.new("RGB", (500, 500), WHITE)
    draw = ImageDraw.Draw(image)
    draw.ellipse((40, 40, 460, 460), fill=BLACK)
    # enclosed disc in the paper colour
    draw.ellipse((120, 120, 380, 380), fill=WHITE)
    result = engine.analyze_image(save(image, tmp_path, "w.png"),
                                  AnalyzeOptions())
    assert result.background_removed
    assert_colours(result.palette, BLACK, WHITE)
    # the lightest entry is the enclosed white
    white = max(result.palette, key=lambda c: sum(c.source_rgb))
    assert white.area_share > 0.25, "the enclosed disc counts, the rest not"


def test_one_colour_motif_gets_a_base(tmp_path):
    """A transparent silhouette prints on a contrasting plate.

    Args:
        tmp_path: Folder.
    """
    image = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((40, 40, 360, 360), fill=(*GREEN, 255))
    result = engine.analyze_image(save(image, tmp_path, "s.png"),
                                  AnalyzeOptions())
    # the user is told about the invented plate
    assert "base_colour_added" in result.warnings
    assert result.background_removed
    assert len(result.palette) == 2
    assert result.palette[0].area_share == 0
    # the motif colour itself is unchanged
    assert result.palette[1].source_rgb == pytest.approx(GREEN, abs=6)


@pytest.mark.parametrize("colour", [WHITE, BLACK, RED])
def test_single_colour_image_is_refused(tmp_path, colour):
    """Nothing to print is a clear error. Args: tmp_path, colour."""
    path = save(Image.new("RGB", (100, 100), colour), tmp_path, "one.png")
    with pytest.raises(ReliefError) as raised:
        engine.analyze_image(path, AnalyzeOptions())
    # a translatable code, not a crash
    assert raised.value.code == "single_colour"


def test_photo_is_recognised_and_limited(photo_png):
    """Photo mode quantises and respects the limit. Args: photo_png."""
    result = engine.analyze_image(photo_png, AnalyzeOptions())
    assert result.mode == "photo"
    assert 2 <= len(result.palette) <= 8
    # no uniform border to remove
    assert "background_not_removed" in result.warnings
    limited = engine.analyze_image(photo_png, AnalyzeOptions(max_colours=3))
    assert len(limited.palette) == 3
    light = [sum(c.source_rgb) for c in limited.palette]
    # dark to light gives a readable relief
    assert light[0] == min(light), "the darkest tone is the base plate"


def test_maximum_count_and_determinism(tmp_path):
    """The limit merges colours; equal input gives equal output.

    Args:
        tmp_path: Folder.
    """
    image = Image.new("RGB", (600, 200), WHITE)
    draw = ImageDraw.Draw(image)
    colours = (BLACK, RED, BLUE, GREEN, GOLD)
    # five bars side by side
    for number, colour in enumerate(colours):
        draw.rectangle((20 + 115 * number, 20, 120 + 115 * number, 180),
                       fill=colour)
    path = save(image, tmp_path, "five.png")
    assert_colours(palette_of(path), *colours)
    # the limit is honoured by merging
    assert len(palette_of(path, max_colours=3)) == 3
    assert palette_of(path) == palette_of(path)
    with pytest.raises(ReliefError):
        palette_of(path, max_colours=9)


def test_two_colour_split_follows_lightness(tmp_path):
    """Light colours raise on a dark base, dark ones join it.

    Args:
        tmp_path: Folder.
    """
    image = Image.new("RGB", (500, 500), BLACK)
    draw = ImageDraw.Draw(image)
    for left, colour in ((40, WHITE), (190, BLUE), (340, GOLD)):
        # three bars on black
        draw.rectangle((left, 150, left + 120, 350), fill=colour)
    palette = palette_of(save(image, tmp_path, "t.png"), background="keep")
    group = {c.filament_hex: c.two_colour_group for c in palette}
    assert palette[0].filament_hex == "#000000"
    # white rises, black stays in the plate
    assert group["#000000"] == "base" and group["#FFFFFF"] == "relief"
    assert [c.two_colour_group for c in palette
            if nearest_distance((c,), GOLD) < 14] == ["relief"]
    assert [c.two_colour_group for c in palette
            if nearest_distance((c,), BLUE) < 14] == ["base"]


def test_low_resolution_and_keep(tmp_path):
    """Small uploads are flagged; keep removes nothing. Args: tmp_path."""
    path = save(badge(200), tmp_path, "small.png")
    assert "low_resolution" in engine.analyze_image(
        path, AnalyzeOptions()).warnings
    kept = engine.analyze_image(path, AnalyzeOptions(background="keep"))
    # the paper stays part of the motif
    assert not kept.background_removed
    assert "background_not_removed" not in kept.warnings
    assert nearest_distance(kept.palette, WHITE) < 8

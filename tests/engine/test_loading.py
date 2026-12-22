"""Upload handling: formats, limits and safe SVG rendering."""
import numpy as np
import pytest
from engine_helpers import badge, save

# writes the odd formats
from PIL import Image

from relief_anything import engine
from relief_anything.contracts import ReliefError
from relief_anything.engine import settings

# namespace shared by the SVG cases
SVG_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" '


def error_code(path) -> str:
    """Code of the failure when loading a file.

    Args:
        path: File.

    Returns:
        ReliefError code.
    """
    with pytest.raises(ReliefError) as raised:  # must fail cleanly
        engine.load_image(path)
    return raised.value.code


def test_palette_png_keeps_transparency(tmp_path):
    """Indexed PNG with a transparent entry. Args: tmp_path."""
    image = Image.new("P", (40, 30), 0)
    image.putpalette([0, 0, 0, 200, 10, 10])
    image.paste(1, (10, 10, 30, 20))
    # index 0 is declared transparent
    loaded = engine.load_image(save(image, tmp_path, "p.png", transparency=0))
    assert loaded.shape == (30, 40, 4)
    assert loaded[0, 0, 3] == 0 and loaded[15, 20].tolist() == [200, 10, 10, 255]


def test_sixteen_bit_grey_is_scaled_not_clipped(tmp_path):
    """16 bit values map to their high byte. Args: tmp_path."""
    pixels = np.full((20, 20), 0x8000, np.uint16)
    path = save(Image.fromarray(pixels), tmp_path, "g16.png")
    assert engine.load_image(path)[5, 5].tolist() == [128, 128, 128, 255]


def test_cmyk_jpeg_and_webp(tmp_path):
    """Print shop and web formats decode to RGB. Args: tmp_path."""
    cmyk = Image.new("CMYK", (32, 32), (0, 255, 255, 0))
    red = engine.load_image(save(cmyk, tmp_path, "c.jpg"))[16, 16]
    assert red[0] > 200 and red[1] < 60 and red[2] < 60
    # lossless, so the colour is exact
    webp = save(Image.new("RGB", (32, 32), (10, 200, 30)), tmp_path,
                "w.webp", lossless=True)
    assert engine.load_image(webp)[0, 0].tolist() == [10, 200, 30, 255]


def test_exif_orientation_is_applied(tmp_path):
    """A rotated camera picture comes out upright. Args: tmp_path."""
    image = Image.new("RGB", (60, 20), "white")
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees clockwise
    path = save(image, tmp_path, "r.jpg", exif=exif)
    assert engine.load_image(path).shape[:2] == (60, 20)


def test_limits_are_checked_before_decoding(tmp_path, monkeypatch):
    """Pixel count, minimum size and garbage. Args: tmp_path, monkeypatch."""
    big = save(badge(200), tmp_path, "big.png")
    monkeypatch.setattr(settings, "MAX_INPUT_PIXELS", 1000)
    monkeypatch.setattr(Image.Image, "load",
                        lambda self: pytest.fail("decoded a too large file"))
    # refused from the header alone
    assert error_code(big) == "image_too_large"
    monkeypatch.undo()
    tiny = save(Image.new("RGB", (8, 8)), tmp_path, "tiny.png")
    assert error_code(tiny) == "image_too_small"
    # random bytes under an image name
    (tmp_path / "junk.png").write_bytes(b"not an image at all")
    assert error_code(tmp_path / "junk.png") == "image_unreadable"
    (tmp_path / "cut.png").write_bytes(big.read_bytes()[:120])
    assert error_code(tmp_path / "cut.png") == "image_unreadable"
    # a vanished upload is reported the same way
    assert error_code(tmp_path / "missing.png") == "image_unreadable"


def test_svg_is_rendered_at_print_resolution(tmp_path):
    """The long side gets the raster size, shapes stay sharp.

    Args:
        tmp_path: Folder.
    """
    path = tmp_path / "a.svg"
    path.write_text(SVG_HEAD + 'width="20mm" height="10mm" viewBox="0 0 2 1">'
                    '<rect width="1" height="1" fill="#0000ff"/></svg>')
    image = engine.load_image(path)
    # 2:1 aspect at the raster resolution
    assert image.shape == (settings.SVG_RASTER_PX // 2,
                           settings.SVG_RASTER_PX, 4)
    assert image[700, 700].tolist() == [0, 0, 255, 255]
    assert image[700, 2500, 3] == 0


def test_svg_never_loads_outside_files(tmp_path):
    """Absolute paths, relative paths and CSS links are cut off.

    Args:
        tmp_path: Folder.
    """
    secret = save(Image.new("RGB", (50, 50), "red"), tmp_path, "secret.png")
    path = tmp_path / "evil.svg"
    path.write_text(
        SVG_HEAD + 'xmlns:xlink="http://www.w3.org/1999/xlink" '
        'viewBox="0 0 100 100">'
        f'<image href="{secret}" width="40" height="40"/>'
        '<image xlink:href="secret.png" x="40" width="40" height="40"/>'
        '<rect y="60" width="20" height="20" fill="black"/></svg>')
    # render with both links present
    image = engine.load_image(path)
    red = (image[..., 0] > 200) & (image[..., 1] < 50) & (image[..., 3] > 0)
    assert not red.any(), "the referenced file leaked into the render"


def test_svg_entity_bombs_and_broken_files(tmp_path):
    """Entity declarations and non-SVG XML are refused. Args: tmp_path."""
    bomb = tmp_path / "bomb.svg"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaa">]>'
                    + SVG_HEAD + 'viewBox="0 0 1 1"><text>&a;</text></svg>')
    assert error_code(bomb) == "image_unreadable"
    # unclosed element
    broken = tmp_path / "broken.svg"
    broken.write_text(SVG_HEAD + 'viewBox="0 0 1 1"><rect></svg>')
    assert error_code(broken) == "image_unreadable"
    sizeless = tmp_path / "none.svg"
    # neither size nor viewBox
    sizeless.write_text(SVG_HEAD + "></svg>")
    assert error_code(sizeless) == "image_unreadable"

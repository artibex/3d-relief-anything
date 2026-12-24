"""Read an uploaded image into an RGBA array.

Usage: ``load_image(path) -> (H, W, 4) uint8``. The pixel count is
checked from the header before anything is decoded.
"""
import io  # PIL reads from memory
import warnings  # PIL reports bombs as warnings
from pathlib import Path  # upload location

import numpy as np  # result array
from PIL import Image, ImageCms, ImageOps  # decoding and orientation

from relief_anything.contracts import ReliefError  # expected failures
from relief_anything.engine import settings  # limits
from relief_anything.engine.svg import is_svg, rasterise_svg  # vector input

RASTER_FORMATS = ("PNG", "JPEG", "WEBP", "MPO")  # MPO: phone JPEGs
WIDE_GREY_MODES = ("I", "I;16", "I;16B", "I;16L")  # 16 bit greyscale


def _read_bytes(path: Path) -> bytes:
    """Read the upload with the size limit applied.

    Args:
        path: File to read.

    Returns:
        File content.
    """
    try:  # missing or unreadable files
        size = path.stat().st_size
        if size > settings.MAX_INPUT_BYTES:  # refuse before reading
            raise ReliefError("image_too_large", "file too large")
        return path.read_bytes()
    except OSError as error:  # never leak the server path
        raise ReliefError("image_unreadable", "file cannot be read") from error


def _check_size(width: int, height: int) -> None:
    """Refuse images outside the pixel limits.

    Args:
        width: Image width from the header.
        height: Image height from the header.

    Returns:
        None; raises ReliefError.
    """
    if width * height > settings.MAX_INPUT_PIXELS:  # bomb guard
        raise ReliefError("image_too_large", f"{width}x{height} pixels")
    if min(width, height) < settings.MIN_INPUT_PX:  # nothing to print
        raise ReliefError("image_too_small", f"{width}x{height} pixels")


def _to_srgb(image: Image.Image) -> Image.Image:
    """Apply an embedded ICC profile of CMYK files.

    Args:
        image: Decoded image in CMYK mode.

    Returns:
        RGB image.
    """
    profile = image.info.get("icc_profile")  # print files carry one
    if profile:  # plain conversion looks far too saturated
        try:  # broken profiles fall back to the plain formula
            source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            target = ImageCms.createProfile("sRGB")
            return ImageCms.profileToProfile(
                image, source, target, outputMode="RGB")
        except (ImageCms.PyCMSError, OSError):  # unusable profile
            pass
    return image.convert("RGB")


def _to_rgba(image: Image.Image) -> Image.Image:
    """Convert any PIL mode to RGBA without clipping 16 bit data.

    Args:
        image: Decoded image.

    Returns:
        RGBA image.
    """
    if image.mode in WIDE_GREY_MODES:  # convert() would clip at 255
        wide = np.asarray(image).astype(np.int64)  # full precision
        image = Image.fromarray((np.clip(wide, 0, 65535) >> 8).astype(np.uint8))
    elif image.mode == "CMYK":  # print-shop JPEG
        image = _to_srgb(image)
    return image.convert("RGBA")  # palette transparency is kept


def _decode(data: bytes) -> np.ndarray:
    """Decode raster bytes after checking the header.

    Args:
        data: PNG, JPEG or WebP content.

    Returns:
        RGBA uint8 array in display orientation.
    """
    try:  # everything PIL may raise becomes one code
        with warnings.catch_warnings():  # bomb warning -> error
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data), formats=RASTER_FORMATS)
            _check_size(*image.size)  # header only so far
            image.load()  # now the pixels
            upright = ImageOps.exif_transpose(image)  # camera rotation
            return np.array(_to_rgba(upright))
    except ReliefError:  # keep the precise code
        raise
    except (Image.DecompressionBombError,
            Image.DecompressionBombWarning) as error:  # header lies big
        raise ReliefError("image_too_large", "too many pixels") from error
    except Exception as error:  # truncated, unknown or hostile files
        raise ReliefError("image_unreadable", "cannot decode") from error


def read_image(path: Path) -> tuple[np.ndarray, bool, bool]:
    """Read an upload and report what the reading did to a vector file.

    Args:
        path: PNG, JPEG, WebP, SVG or SVGZ file.

    Returns:
        (RGBA uint8 array, True for SVG input, True when its effects are missing).
    """
    data = _read_bytes(Path(path))  # size checked
    vector = is_svg(data)  # decided by content, not by the suffix
    effects_removed = False  # only drawings have effects
    if vector:  # render first, then decode like any PNG
        data, effects_removed = rasterise_svg(data)
    return _decode(data), vector, effects_removed


def load_image(path: Path) -> np.ndarray:
    """Read an upload as RGBA.

    Args:
        path: PNG, JPEG, WebP, SVG or SVGZ file.

    Returns:
        RGBA uint8 array (height, width, 4).
    """
    return read_image(path)[0]

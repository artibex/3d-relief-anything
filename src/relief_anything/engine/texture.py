"""Surface texture from the shading inside the top colour.

Usage: ``shading_height_map(...)`` gives a plain 0..1 array (another
source, such as a depth model, may supply it instead);
``texture_grid(...)`` turns it into heights on the mesh grid.
"""
from dataclasses import dataclass  # grid container

import cv2  # blur, resampling
import numpy as np  # arrays

from relief_anything.engine import settings  # texture sizes

PERCENT_LOW, PERCENT_HIGH = 3.0, 97.0  # normalisation percentiles
CELL_MARGIN = 5  # kernel: two grid cells of safety around the area


@dataclass(frozen=True, eq=False)
class TextureGrid:
    """Height field of the textured skin."""

    heights: np.ndarray  # (ny + 1, nx + 1) extra height in mm, row 0 = y 0
    cells: np.ndarray  # (ny, nx) cells that may touch the texture
    pitch_mm: float  # vertex spacing
    offset: np.ndarray  # model position of the grid's first vertex


def normalise(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Scale values to 0..1 by percentiles inside the mask.

    Args:
        values: Float array.
        mask: Area used for the statistics.

    Returns:
        Float32 array clipped to 0..1.
    """
    low, high = np.percentile(values[mask], [PERCENT_LOW, PERCENT_HIGH])
    scaled = (values - low) / max(high - low, 1e-6)  # linear stretch
    return np.clip(scaled, 0.0, 1.0).astype(np.float32)


def shading_height_map(lightness: np.ndarray,
                       area: np.ndarray) -> np.ndarray | None:
    """Relative surface height from the shading of one colour.

    Args:
        lightness: Lab L of the image.
        area: Pixels of the top colour that may be textured.

    Returns:
        Float32 array 0..1, or None for an evenly coloured area.
    """
    inner = cv2.erode(area.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    if inner.sum() < settings.MIN_PATCH_PX:  # nothing worth shaping
        return None
    low, high = np.percentile(lightness[inner], [5, 95])  # shading range
    if high - low < settings.TEXTURE_EVEN_L_RANGE:  # evenly coloured
        return None
    return normalise(lightness, inner)  # light = high, dark = low


def texture_heights(height_map: np.ndarray, area: np.ndarray,
                    px_mm: float, texture_mm: float) -> np.ndarray:
    """Extra height in millimetres for every pixel.

    Args:
        height_map: Relative height 0..1.
        area: Textured pixels.
        px_mm: Pixel pitch.
        texture_mm: Largest extra height.

    Returns:
        Float32 field from the minimum to the maximum texture height.
    """
    weight = area.astype(np.float32)  # blur only inside the area
    sigma = settings.TEXTURE_BLUR_MM / px_mm  # blur in pixels
    top = cv2.GaussianBlur(height_map * weight, (0, 0), sigma)
    bottom = cv2.GaussianBlur(weight, (0, 0), sigma)  # coverage
    smooth = top / np.maximum(bottom, 1e-4)  # normalised convolution
    unit = normalise(smooth, area) * weight  # zero outside the area
    span = texture_mm - settings.TEXTURE_MIN_MM  # usable range
    return settings.TEXTURE_MIN_MM + span * unit


def texture_grid(height_map: np.ndarray, area: np.ndarray, px_mm: float,
                 long_side_mm: float, origin: np.ndarray,
                 texture_mm: float) -> TextureGrid:
    """Sample the texture on the vertex grid of the skin.

    Args:
        height_map: Relative height 0..1.
        area: Textured pixels.
        px_mm: Pixel pitch.
        long_side_mm: Long side of the plate.
        origin: Model origin in image millimetres (lower left).
        texture_mm: Largest extra height.

    Returns:
        TextureGrid in model coordinates.
    """
    field = texture_heights(height_map, area, px_mm, texture_mm)
    pitch = max(settings.TEXTURE_GRID_MM,
                long_side_mm / settings.TEXTURE_MAX_CELLS)  # vertex pitch
    rows, cols = field.shape  # image size
    nx = int(np.ceil(cols * px_mm / pitch))  # cells along x
    ny = int(np.ceil(rows * px_mm / pitch))  # cells along y
    xs = np.arange(nx + 1) * pitch  # vertex x in image mm
    ys = np.arange(ny + 1) * pitch  # vertex y, bottom up
    map_x = np.tile((xs / px_mm - 0.5).astype(np.float32), (ny + 1, 1))
    column = ((rows * px_mm - ys) / px_mm - 0.5).astype(np.float32)
    map_y = np.tile(column[:, None], (1, nx + 1))  # y flip
    heights = cv2.remap(field, map_x, map_y, cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REPLICATE)
    covered = cv2.resize(area[::-1].astype(np.float32), (nx, ny),
                         interpolation=cv2.INTER_AREA) > 0
    kernel = np.ones((CELL_MARGIN, CELL_MARGIN), np.uint8)  # margin
    cells = cv2.dilate(covered.astype(np.uint8), kernel) > 0
    return TextureGrid(heights, cells, pitch, -np.asarray(origin))

"""Colour conversions shared by palette, classification and preview.

Usage: ``rgb_to_lab(image)``; all distances are CIE76 in Lab with
L from 0 to 100 and a/b from about -128 to 127.
"""
import cv2  # colour space conversion
import numpy as np  # array maths

from relief_anything.contracts import ReliefError  # bad user colours

CHUNK_PIXELS = 200_000  # pixels compared with all centres at once


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert RGB uint8 data to float32 Lab.

    Args:
        rgb: Array (..., 3) of uint8 values.

    Returns:
        Float32 Lab array of the same shape.
    """
    flat = rgb.reshape(-1, 1, 3) if rgb.ndim != 3 else rgb  # cv2 wants 3D
    scaled = flat.astype(np.float32) / 255.0  # float Lab needs 0..1
    lab = cv2.cvtColor(scaled, cv2.COLOR_RGB2LAB)  # true L, a, b
    return lab.reshape(rgb.shape)


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    """Convert float Lab colours back to RGB uint8.

    Args:
        lab: Array (N, 3) of Lab colours.

    Returns:
        Uint8 array (N, 3).
    """
    cube = np.asarray(lab, np.float32).reshape(-1, 1, 3)  # cv2 layout
    rgb = cv2.cvtColor(cube, cv2.COLOR_LAB2RGB).reshape(-1, 3)  # 0..1
    return np.clip(np.rint(rgb * 255.0), 0, 255).astype(np.uint8)


def parse_hex(text: str) -> tuple[int, int, int]:
    """Read a filament colour.

    Args:
        text: Colour as ``#RRGGBB``.

    Returns:
        The RGB triple.
    """
    digits = text[1:] if text.startswith("#") else text  # drop the hash
    try:  # user input: anything may arrive here
        if len(digits) != 6:  # short and long forms are refused
            raise ValueError(text)
        value = int(digits, 16)  # all six digits at once
    except ValueError as error:  # translated by the web layer
        raise ReliefError("invalid_request", f"bad colour {text!r}") from error
    return (value >> 16, (value >> 8) & 255, value & 255)


def format_hex(rgb) -> str:
    """Write an RGB triple as ``#RRGGBB``.

    Args:
        rgb: Three integers from 0 to 255.

    Returns:
        Upper case hex colour.
    """
    return "#" + "".join(f"{int(channel):02X}" for channel in rgb)


def lightness_of(rgb) -> float:
    """Lab lightness of one colour.

    Args:
        rgb: RGB triple.

    Returns:
        L from 0 to 100.
    """
    return float(rgb_to_lab(np.array(rgb, np.uint8).reshape(1, 3))[0, 0])


def distances_to(lab: np.ndarray, centres: np.ndarray) -> np.ndarray:
    """Distance of every colour to every centre, one centre at a time.

    Args:
        lab: Array (..., 3) of Lab colours.
        centres: Array (K, 3) of Lab colours.

    Returns:
        Float32 array (..., K).
    """
    out = np.empty(lab.shape[:-1] + (len(centres),), np.float32)  # result
    for index, centre in enumerate(np.asarray(centres, np.float32)):
        difference = lab - centre  # broadcast over all pixels
        out[..., index] = np.sqrt(np.einsum("...i,...i", difference, difference))
    return out


def nearest_centre(lab: np.ndarray, centres: np.ndarray) -> tuple:
    """Closest centre and its distance, memory-friendly for large images.

    Args:
        lab: Array (..., 3) of Lab colours.
        centres: Array (K, 3) of Lab colours.

    Returns:
        (uint8 index array, float32 distance array).
    """
    table = np.asarray(centres, np.float32)  # (K, 3)
    pixels = lab.reshape(-1, 3).astype(np.float32, copy=False)
    index = np.empty(len(pixels), np.uint8)  # winning centre
    best = np.empty(len(pixels), np.float32)  # its distance
    offsets = (table ** 2).sum(axis=1)  # |c|^2 per centre
    for start in range(0, len(pixels), CHUNK_PIXELS):  # bounded memory
        chunk = pixels[start:start + CHUNK_PIXELS]
        # einsum stays on one core; BLAS would spin on all of them
        squared = offsets - 2.0 * np.einsum("ij,kj->ik", chunk, table)
        winner = squared.argmin(axis=1)  # ties keep the earlier centre
        difference = chunk - table[winner]  # exact distance again
        stop = start + len(chunk)  # end of this chunk
        index[start:stop] = winner
        best[start:stop] = np.sqrt(
            np.einsum("ij,ij->i", difference, difference))
    return index.reshape(lab.shape[:-1]), best.reshape(lab.shape[:-1])

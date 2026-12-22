"""Fast raster primitives shared by the 2D steps.

Usage: ``distance_inside(mask)`` and ``present_labels(labels)``.
"""
import cv2  # exact Euclidean distance, much faster than scipy
import numpy as np  # arrays


def distance_inside(mask: np.ndarray) -> np.ndarray:
    """Euclidean distance of every set pixel to the nearest unset one.

    Args:
        mask: Bool mask.

    Returns:
        Float32 distances, 0 outside the mask. A mask without any unset
        pixel gets a huge distance everywhere.
    """
    return cv2.distanceTransform(
        mask.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)


def present_labels(labels: np.ndarray) -> list:
    """Values that occur in a uint8 map, ascending.

    Args:
        labels: Uint8 array.

    Returns:
        List of ints.
    """
    counts = np.bincount(labels.ravel(), minlength=1)  # far faster than
    return [int(value) for value in np.flatnonzero(counts)]  # sorting

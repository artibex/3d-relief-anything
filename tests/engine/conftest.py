"""Fixtures of the engine tests: images drawn by code, built once."""
from pathlib import Path

import numpy as np
import pytest

# drawing helpers shared with the test modules
from engine_helpers import BLACK, GOLD, RED, WHITE, badge, save
from PIL import Image, ImageDraw, ImageFilter


@pytest.fixture(scope="session")
def pictures(tmp_path_factory) -> Path:
    """Folder for images shared by several tests.

    Args:
        tmp_path_factory: pytest factory.

    Returns:
        Folder path.
    """
    return tmp_path_factory.mktemp("pictures")


@pytest.fixture(scope="session")
def badge_png(pictures) -> Path:
    """The standard flat logo.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    return save(badge(), pictures, "badge.png")


@pytest.fixture(scope="session")
def ring_png(pictures) -> Path:
    """Gold ring with a real hole on transparency.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    image = Image.new("RGBA", (500, 500), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((20, 20, 480, 480), fill=(*GOLD, 255))
    # cut the hole out of the disc
    draw.ellipse((140, 140, 360, 360), fill=(0, 0, 0, 0))
    return save(image, pictures, "ring.png")


@pytest.fixture(scope="session")
def letters_png(pictures) -> Path:
    """Separate block letters, far apart, on white.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    image = Image.new("RGB", (900, 260), WHITE)
    draw = ImageDraw.Draw(image)
    for left in (20, 380, 740):  # three separate "I"
        draw.rectangle((left, 40, left + 140, 220), fill=BLACK)
        draw.rectangle((left + 40, 90, left + 100, 170), fill=RED)
    return save(image, pictures, "letters.png")


@pytest.fixture(scope="session")
def noisy_jpg(pictures) -> Path:
    """The logo with grain and strong JPEG compression.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    pixels = np.asarray(badge(), np.float32)  # clean drawing
    noise = np.random.default_rng(7).normal(0, 7, pixels.shape)  # seeded
    noisy = np.clip(pixels + noise, 0, 255).astype(np.uint8)
    return save(Image.fromarray(noisy), pictures, "noisy.jpg", quality=55)


@pytest.fixture(scope="session")
def photo_png(pictures) -> Path:
    """Photo-like picture: soft colour clouds and texture everywhere.

    Args:
        pictures: Shared folder.

    Returns:
        Path.
    """
    generator = np.random.default_rng(3)  # reproducible
    coarse = generator.integers(0, 256, (7, 9, 3), np.uint8)
    cloud = Image.fromarray(coarse).resize((540, 420), Image.BICUBIC)
    grain = generator.normal(0, 9, (420, 540, 3))  # film grain
    pixels = np.clip(np.asarray(cloud, np.float32) + grain, 0, 255)
    image = Image.fromarray(pixels.astype(np.uint8))
    return save(image.filter(ImageFilter.GaussianBlur(0.6)), pictures,
                "photo.png")

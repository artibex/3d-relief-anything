"""One run of the real model; skipped unless its file and runtime are there."""
from __future__ import annotations

import importlib.util  # is the runtime installed?
import os  # model path
from pathlib import Path  # files

import numpy as np  # pixels
import pytest  # skip and marker
from PIL import Image, ImageDraw  # test photo

from relief_anything.build import Backends
from relief_anything.photo_ai.isolated import run_cut_out
from relief_anything.runtime.settings import Settings

# Read at import time, before fixtures clear the RELIEF_* variables.
MODEL = os.environ.get("RELIEF_PHOTO_AI_MODEL", "")


def draw_scene() -> Image.Image:
    """Draw a shaded ball on a two-tone background with grain.

    Returns:
        RGB picture.
    """
    rows, columns = np.mgrid[0:600, 0:800].astype(np.float32)
    wall = np.dstack([170 - columns / 10, 180 - columns / 12, 175 - columns / 14])
    wall[rows > 450] = (130, 95, 65)
    # Distance from the centre in ball radii.
    across, down = (columns - 400) / 160, (rows - 320) / 160
    ball = across**2 + down**2 < 1
    light = 0.35 + 0.65 * np.sqrt(np.clip(1 - across**2 - down**2, 0, 1))
    # The ball replaces wall and table.
    wall[ball] = np.dstack([200 * light, 40 * light, 30 * light])[ball]
    grain = np.random.default_rng(1).uniform(-8, 8, wall.shape)
    image = Image.fromarray(np.clip(wall + grain, 0, 255).astype(np.uint8))
    # The edge of the table, a line the model has to ignore.
    ImageDraw.Draw(image).line((0, 450, 799, 450), (90, 60, 40), 3)
    return image


@pytest.mark.photo_model
def test_real_model_cuts_out_a_drawn_ball(tmp_path: Path):
    """The pinned model finds the ball and nothing else."""
    if not MODEL:
        pytest.skip("set RELIEF_PHOTO_AI_MODEL to run the real photo model")
    if importlib.util.find_spec("onnxruntime") is None:
        # The extra is not part of the development environment.
        pytest.skip("install the photo-ai extra to run the real photo model")
    source, target = tmp_path / "ball.png", tmp_path / "cut.png"
    draw_scene().save(source)
    # The real process with its guard and limits.
    codes = run_cut_out(
        source,
        target,
        settings=Settings(photo_ai_model=MODEL),
        backends=Backends(),
    )
    assert codes == ()
    alpha = np.asarray(Image.open(target))[..., 3]
    # The ground truth is known because the picture is drawn.
    rows, columns = np.mgrid[0:600, 0:800]
    ball = (columns - 400) ** 2 + (rows - 320) ** 2 < 160**2
    inside = alpha >= 128
    # Intersection over union of found and drawn ball.
    overlap = (inside & ball).sum() / (inside | ball).sum()
    assert overlap > 0.9, overlap

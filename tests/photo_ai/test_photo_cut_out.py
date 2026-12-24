"""The cut-out pipeline with a fake model session: no onnxruntime, no weights."""
from __future__ import annotations

import sys  # hide the runtime
from pathlib import Path  # files
from types import SimpleNamespace  # fake model input

import numpy as np  # pixels
import pytest  # fixtures
from PIL import Image, ImageDraw  # test photo

from relief_anything import engine, photo_ai
from relief_anything.contracts import AnalyzeOptions, ReliefError
from relief_anything.photo_ai import cutout, matte, network

# Patched where the guard looks it up.
from relief_anything.runtime import resources

SIZE = (600, 400)  # width and height of the test photo
RED, GREEN = (210, 30, 30), (30, 140, 60)  # subject and background
DISC = (200, 100, 400, 300)  # main subject
SECOND = (460, 150, 540, 250)  # a real second subject
SPECK = (20, 20, 25, 25)  # a stray piece


class FakeSession:
    """Stands for the onnxruntime session: draws the given ovals as subject."""

    def __init__(self, ovals) -> None:
        """Remember what the "model" finds.

        Args:
            ovals: Boxes in pixels of the test photo.

        Returns:
            Nothing.
        """
        self.ovals = ovals
        self.feeds = []

    def get_inputs(self):
        """Name the single input.

        Returns:
            List with one input description.
        """
        return [SimpleNamespace(name="input_image")]

    def run(self, _outputs, feed):
        """Answer with logits at the network size.

        Args:
            _outputs: Unused.
            feed: Input tensor by name.

        Returns:
            [logits (1, 1, 1024, 1024)].
        """
        self.feeds.append(feed["input_image"])
        mask = Image.new("F", SIZE, -20.0)
        pen = ImageDraw.Draw(mask)
        # Subjects are bright in the logits, everything else dark.
        for oval in self.ovals:
            pen.ellipse(oval, fill=20.0)
        side = network.NETWORK_PX
        # The real network answers at its own resolution.
        small = mask.resize((side, side), Image.Resampling.BILINEAR)
        return [np.asarray(small, np.float32)[None, None]]


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    """A photo with a red disc, a second disc and a speck on green."""
    image = Image.new("RGB", SIZE, GREEN)
    pen = ImageDraw.Draw(image)
    for oval in (DISC, SECOND, SPECK):
        # The same discs that the fake model will report.
        pen.ellipse(oval, fill=RED)
    path = tmp_path / "photo.png"
    image.save(path)
    return path


@pytest.fixture
def model(tmp_path: Path) -> Path:
    """A file that stands for the weights."""
    path = tmp_path / "model.onnx"
    path.write_bytes(b"fake")
    return path


def use_session(monkeypatch, ovals=(DISC, SECOND, SPECK)) -> FakeSession:
    """Put a fake session in place of the real one.

    Args:
        monkeypatch: pytest helper.
        ovals: What the fake finds.

    Returns:
        The fake, to inspect its calls.
    """
    session = FakeSession(ovals)
    monkeypatch.setattr(cutout, "open_session", lambda _path, _threads: session)
    return session


def run(photo: Path, target: Path, model: Path, memory_mb: int = 0) -> tuple:
    """Cut out in this process.

    Args:
        photo: Source.
        target: Result file.
        model: Weights file.
        memory_mb: Needed memory, 0 = no guard.

    Returns:
        Warning codes.
    """
    steps = []
    codes = photo_ai.cut_out(
        photo, target, lambda *step: steps.append(step), model, memory_mb
    )
    assert [fraction for fraction, _ in steps] == sorted(f for f, _ in steps)
    # The page shows these fractions as a progress bar.
    return codes


def test_cut_out_keeps_both_subjects_and_drops_the_speck(
    photo, model, tmp_path, monkeypatch
):
    """The mask has the size of the image and only real subjects."""
    use_session(monkeypatch)
    target = tmp_path / "cut.png"
    assert run(photo, target, model) == ()
    # Alpha carries the mask.
    result = np.asarray(Image.open(target))
    assert result.shape == (SIZE[1], SIZE[0], 4)
    alpha = result[..., 3]
    # Centres of the main and of the second disc.
    assert alpha[200, 300] == 255 and alpha[200, 500] == 255
    assert alpha[22, 22] == 0 and alpha[50, 100] == 0
    # No half-written file stays behind.
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "cut.png",
        "model.onnx",
        "photo.png",
    ]


def test_no_background_colour_stays_at_the_edge(photo, model, tmp_path, monkeypatch):
    """A mask one pixel too wide must not give a green rim."""
    wide = (DISC[0] - 1, DISC[1] - 1, DISC[2] + 1, DISC[3] + 1)
    use_session(monkeypatch, (wide,))
    target = tmp_path / "cut.png"
    # The written file is what the engine will read.
    run(photo, target, model)
    result = np.asarray(Image.open(target)).astype(int)
    # Far outside pixels carry the colour of the subject, so scaling is safe.
    red, green = result[..., 0], result[..., 1]
    outside = result[..., 3] == 0
    assert (red[outside] > green[outside]).mean() > 0.99


def test_engine_reads_the_cut_out_as_removed_background(
    photo, model, tmp_path, monkeypatch
):
    """The engine needs no change: transparency already has priority there."""
    use_session(monkeypatch)
    target = tmp_path / "cut.png"
    run(photo, target, model)
    # Without the cut-out the striped photo keeps everything.
    assert not engine.analyze_image(photo, AnalyzeOptions(background="keep")
                                    ).background_removed
    assert engine.analyze_image(target, AnalyzeOptions()).background_removed


def test_input_follows_the_official_preprocessing():
    """Bilinear to 1024, values / 255, ImageNet statistics, channels first."""
    colour = np.array([200, 100, 50], np.uint8)
    feed = network.input_tensor(np.tile(colour, (30, 50, 1)))
    assert feed.shape == (1, 3, 1024, 1024) and feed.dtype == np.float32
    # The formula of the torchvision transforms in the BiRefNet repository.
    expected = (colour / 255 - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    np.testing.assert_allclose(feed[0, :, 512, 512], expected, rtol=1e-5)


def test_too_small_a_mask_is_no_subject(photo, model, tmp_path, monkeypatch):
    """Below 3 % of the picture the original is kept."""
    use_session(monkeypatch, ((0, 0, 60, 60),))
    target = tmp_path / "cut.png"
    assert run(photo, target, model) == ("no_subject_found",)
    # The caller then keeps using the upload.
    assert not target.exists()


@pytest.mark.parametrize("kind", ["transparent", "svg"])
def test_cut_out_images_never_reach_the_model(tmp_path, monkeypatch, kind):
    """Real transparency and drawings are used as they are."""
    session = use_session(monkeypatch)
    source = tmp_path / ("drawing.svg" if kind == "svg" else "clear.png")
    if kind == "svg":
        # An SVG has no photo background to remove.
        source.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="90" height="90">'
            '<rect width="90" height="90" fill="#c00"/></svg>'
        )
    else:
        image = Image.new("RGBA", (90, 90), (0, 0, 0, 0))
        ImageDraw.Draw(image).ellipse((10, 10, 80, 80), fill=(200, 0, 0, 255))
        # A PNG that somebody has cut out before.
        image.save(source)
    # Neither model nor memory is needed for these.
    codes = run(source, tmp_path / "cut.png", tmp_path / "none.onnx", 10**9)
    assert codes == ("already_transparent",)
    assert not session.feeds and not (tmp_path / "cut.png").exists()


def test_too_little_memory_stops_before_the_model(photo, model, tmp_path, monkeypatch):
    """The guard answers with a code instead of an out-of-memory kill."""
    session = use_session(monkeypatch)
    monkeypatch.setattr(resources, "available_memory_mb", lambda **_: 500)
    with pytest.raises(ReliefError) as refused:
        # With enough memory the same call goes through.
        run(photo, tmp_path / "cut.png", model, 7500)
    assert refused.value.code == "not_enough_memory"
    assert not session.feeds
    # 400 MB fit into the 500 MB that are free.
    assert run(photo, tmp_path / "cut.png", model, 400) == ()


def test_cgroup_cache_counts_as_free_for_the_guard(tmp_path):
    """File cache of a container must not block the model."""
    (tmp_path / "memory.max").write_text(str(8192 * 1024 * 1024))
    (tmp_path / "memory.current").write_text(str(3072 * 1024 * 1024))
    (tmp_path / "memory.stat").write_text(f"anon 1\ninactive_file {2048 * 1024**2}\n")
    # A host with plenty of memory, so the cgroup decides.
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemAvailable: 20000000 kB\n")
    assert resources.available_memory_mb(tmp_path, meminfo) == 5120
    # 2 GB of file cache are given back on top of the 5 GB free.
    assert resources.available_memory_mb(tmp_path, meminfo, reclaim_cache=True) == 7168


def test_missing_model_or_runtime_is_unavailable(photo, model, tmp_path, monkeypatch):
    """Both reasons give the same stable code."""
    with pytest.raises(ReliefError) as missing:
        run(photo, tmp_path / "cut.png", tmp_path / "none.onnx")
    assert missing.value.code == "ai_unavailable"
    # None in sys.modules makes the import fail.
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(ReliefError) as no_runtime:
        network.open_session(model, 1)
    assert no_runtime.value.code == "ai_unavailable"


def test_available_needs_file_and_runtime(model, monkeypatch):
    """Asking never imports the runtime."""
    found = []
    monkeypatch.setattr(
        photo_ai.importlib.util, "find_spec", lambda name: found.append(name) or name
    )
    monkeypatch.delenv("RELIEF_PHOTO_AI_MODEL", raising=False)
    # No setting and no file both mean: no feature.
    assert not photo_ai.available()
    assert not photo_ai.available(model.with_name("none.onnx"))
    assert photo_ai.available(model)
    # The setting alone is enough for a caller without a path.
    monkeypatch.setenv("RELIEF_PHOTO_AI_MODEL", str(model))
    assert photo_ai.available()
    monkeypatch.setattr(photo_ai.importlib.util, "find_spec", lambda _name: None)
    # A missing runtime switches the feature off as well.
    assert not photo_ai.available()


def test_failed_allocations_are_memory_errors():
    """onnxruntime reports them only as text."""
    refused = network.run_failure(RuntimeError("std::bad_alloc"))
    assert refused.code == "not_enough_memory"
    other = RuntimeError("shape mismatch")
    # Other errors are not disguised as memory problems.
    assert network.run_failure(other) is other


def test_one_piece_and_empty_masks_stay_as_they_are():
    """Nothing is dropped when there is nothing to compare with."""
    empty = np.zeros((20, 20), np.float32)
    assert matte.drop_stray_parts(empty) is empty
    one = empty.copy()
    # A single square.
    one[5:10, 5:10] = 1.0
    assert matte.drop_stray_parts(one) is one

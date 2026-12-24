"""N2: a drawing that had to be rendered without its effects says so."""
from __future__ import annotations

from pathlib import Path  # drawing on disk

import pytest  # fixtures
from engine_helpers import request_for  # request with the suggested palette

from relief_anything import cli, engine  # public entry points
from relief_anything.contracts import AnalyzeOptions  # default analysis
from relief_anything.engine import render, svg  # limits; the renderer is replaced
from relief_anything.engine.cache import CACHE  # renders are cached
from relief_anything.runtime.settings import Settings  # preview time limit

CODE = "effects_removed"  # warning under test
SHAPES = (
    '<rect width="100" height="100" fill="#ffffff"/>'
    '<rect x="20" y="20" width="60" height="60" fill="#c02020" filter="url(#f)"/>'
    '<circle cx="50" cy="50" r="20" fill="#202080"/>'
)


def drawing(folder: Path, filters: str = '<filter id="f"/>') -> Path:
    """Write the drawing. Args: folder, filter elements. Returns: path."""
    path = folder / "drawing.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f"{filters}{SHAPES}</svg>"
    )
    return path


@pytest.fixture
def renders(monkeypatch) -> list[str]:
    """Let every render with the effect exceed its limit; no clock is involved.

    Args:
        monkeypatch: pytest helper.

    Returns:
        The texts handed to the limited renderer, in order.
    """
    texts: list[str] = []
    real_render = svg.render_limited

    def limited(text: str, cpu_seconds: int) -> bytes | None:
        """Fail while the effect is used. Returns: PNG or None."""
        texts.append(text)
        return None if "url(#f)" in text else real_render(text, cpu_seconds)

    monkeypatch.setattr(svg, "render_limited", limited)
    CACHE.clear()  # another test may have rendered the same file
    return texts


def all_warnings(path: Path) -> dict[str, tuple]:
    """Warnings of every engine result. Args: drawing. Returns: name -> codes."""
    request = request_for(path, long_sides_mm=(60.0,))
    model = engine.build_variant(path, request, "swap", lambda *_step: None)
    return {
        "analysis": engine.analyze_image(path, AnalyzeOptions()).warnings,
        "surface": engine.preview_surface(path, request, "swap").notes,
        "build": model.notes,
    }


def test_every_result_says_that_effects_were_removed(tmp_path, renders):
    """Analysis, surface and build carry the code, also from the cache."""
    path = drawing(tmp_path)
    first, second = all_warnings(path), all_warnings(path)
    assert all(CODE in codes for codes in first.values()), first
    # The second round renders nothing and must still know it.
    assert second == first
    assert len(renders) == 2


def test_the_picture_preview_works_without_the_effects(tmp_path, renders):
    """The PNG has no place for warnings; the page lists those of the analysis."""
    path = drawing(tmp_path)
    assert engine.render_preview(path, request_for(path), "swap")[:4] == b"\x89PNG"


def test_a_drawing_that_keeps_its_effects_has_no_such_warning(tmp_path):
    """A cheap filter is rendered and nothing is claimed."""
    CACHE.clear()
    path = drawing(tmp_path, '<filter id="f"><feOffset dx="1"/></filter>')
    assert not any(CODE in codes for codes in all_warnings(path).values())


def test_nothing_to_remove_means_nothing_was_removed(tmp_path, monkeypatch):
    """A failed first attempt alone is no lost effect: the word may be a name."""
    real_render = svg.render_limited
    attempts: list[str] = []

    def second_time_lucky(text: str, cpu_seconds: int) -> bytes | None:
        """Fail once, as a busy machine may. Returns: PNG or None."""
        attempts.append(text)
        # Only the first call ends like a render over its limit.
        return real_render(text, cpu_seconds) if len(attempts) > 1 else None

    monkeypatch.setattr(svg, "render_limited", second_time_lucky)
    CACHE.clear()
    path = tmp_path / "named.svg"
    # The same drawing whose shapes no longer use the filter.
    path.write_text(drawing(tmp_path).read_text().replace('filter="url(#f)"', ""))
    assert CODE not in engine.analyze_image(path, AnalyzeOptions()).warnings


def test_both_attempts_fit_into_the_preview_time_limit():
    """The worker must still be alive for the second attempt and the surface."""
    both = render.RENDER_CPU_SECONDS + render.PLAIN_CPU_SECONDS
    # A quarter of the limit is kept for everything around the renderer.
    assert both <= Settings.preview_timeout_s * 3 / 4
    assert render.RENDER_CPU_SECONDS >= 25


def test_the_command_line_prints_the_warning(tmp_path, renders, capsys):
    """Also a build without the page tells the user."""
    out = tmp_path / "out"
    arguments = ["build", str(drawing(tmp_path)), "--out", str(out), "--size", "60"]
    # One variant keeps the test quick.
    assert cli.main([*arguments, "--variant", "swap"]) == 0
    assert f"warning: {CODE}" in capsys.readouterr().err

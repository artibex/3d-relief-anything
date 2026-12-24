"""Browser checks of the limits and of the hints of the 3D preview.

Usage: imported by ``ui_check.py``; ``limits_and_hints(run, url)`` walks one fresh
pass. Refused requests are recorded by the pass and fail the whole check.
"""
from __future__ import annotations

# Slider id of the page -> setting of /api/config.
SLIDERS = {
    "size": "long_sides_mm",
    "colour-count": "colours",
    "height": "relief_scale",
    "margin": "margin_mm",
    "frame": "frame_mm",
    # Under "more".
    "texture": "texture_mm",
    "base-height": "base_mm",
    "min-feature": "min_feature_mm",
    "first-layer": "first_layer_mm",
    "layer": "layer_mm",
    "parts-layer": "parts_layer_mm",
    # Only for the own printer.
    "bed-width": "bed_mm",
    "bed-depth": "bed_mm",
}
# Bounds of a range input as numbers.
BOUNDS = "id => [Number(document.getElementById(id).min), " \
    "Number(document.getElementById(id).max)]"
HINT = "#preview-notes p"  # one hint over the model
# Place of the controls a hint must not push, independent of the scroll position.
LAYOUT = """() => ['.colours', '#sliders-main', '#outlines', '#printer'].map((s) => {
  const box = document.querySelector(s).getBoundingClientRect();
  const scrolled = document.querySelector('.panel-scroll').scrollTop + window.scrollY;
  return [s, Math.round(box.top + scrolled), Math.round(box.height)];
})"""
# A hint that any list of the page shows already.
REPEATED = """() => {
  const listed = [...document.querySelectorAll('#warnings li, #result-warnings li')]
    .map((item) => item.textContent);
  return [...document.querySelectorAll('#preview-notes p')]
    .filter((item) => listed.includes(item.textContent)).length;
}"""


def check_hints(run) -> None:
    """A rim makes the fake engine report a hint; nothing below may move.

    Args:
        run: Pass with an open example.

    Returns:
        Nothing; a missing or jumping hint fails.
    """
    page = run.page
    assert page.locator(HINT).count() == 0, "hint before any change"
    # Screen readers hear changes of this region without being interrupted.
    assert page.get_attribute("#preview-notes", "aria-live") == "polite"
    before, layout = run.surfaces_done(), page.evaluate(LAYOUT)
    # Four steps of half a millimetre by keyboard.
    page.focus("#frame")
    run.press("ArrowRight", 4)
    run.settle(before)
    page.wait_for_selector(HINT)
    # The same places as without the hint.
    moved = page.evaluate(LAYOUT)
    assert moved == layout, f"the hint moved the controls: {layout} -> {moved}"
    run.check("6-hint")
    # Without the rim the hint goes away again.
    before = run.surfaces_done()
    page.click("#frame-reset")
    run.settle(before)
    page.wait_for_selector(HINT, state="detached")


def set_to_end(run, slider: str, key: str) -> None:
    """Move one slider to an end and wait for the answer of the server.

    Args:
        run: Pass with an open example.
        slider: Id of the range input.
        key: "Home" for the lowest, "End" for the highest value.

    Returns:
        Nothing.
    """
    run.page.focus(f"#{slider}")
    run.press(key)
    # The analysis starts after a short pause, then the model follows.
    run.page.wait_for_timeout(600)
    run.settle()


def check_limits(run) -> None:
    """Every slider spans exactly the server's range, and both ends are accepted.

    Args:
        run: Pass with an open example.

    Returns:
        Nothing; a different range fails, a refused value is recorded.
    """
    page = run.page
    limits = page.evaluate("fetch('api/config').then((r) => r.json())")["limits"]
    page.click("#more summary")
    # The own printer brings the two bed sliders.
    page.select_option("#printer", "custom")
    run.settle()
    # First the ranges as the page offers them.
    for slider, setting in SLIDERS.items():
        lowest, highest = limits[setting]
        if slider == "size":
            # The default bed of the own printer ends the size slider earlier.
            highest = min(highest, max(limits["bed_mm"][0], 220))
        assert page.evaluate(BOUNDS, slider) == [lowest, highest], slider
    # Then what the server says to both ends.
    for slider in SLIDERS:
        for key in ("Home", "End"):
            set_to_end(run, slider, key)
        # One extreme at a time, so no two settings contradict each other.
        page.click("#reset-all")
        page.select_option("#printer", "custom")
        run.settle()
    run.check("6-limits")


def check_not_repeated(run) -> None:
    """A hint that the result list shows is not laid over the model again.

    Args:
        run: Pass after check_limits.

    Returns:
        Nothing.
    """
    page = run.page
    page.click("#start-build")
    page.wait_for_selector("#result:not([hidden])")
    # The same change as before, now with the hint already listed.
    before = run.surfaces_done()
    page.focus("#frame")
    run.press("ArrowRight", 4)
    run.settle(before)
    # The list must hold the hint, else there is nothing to repeat.
    assert page.locator("#result-warnings li").count() == 1, "no hint to compare with"
    assert page.evaluate(REPEATED) == 0, "the same hint is visible twice"


def limits_and_hints(run, url: str) -> None:
    """The walk of this module.

    Args:
        run: Fresh pass.
        url: Server address.

    Returns:
        Nothing.
    """
    run.open_example(url)
    check_hints(run)
    # The build comes last and leaves a list to compare with.
    check_limits(run)
    check_not_repeated(run)

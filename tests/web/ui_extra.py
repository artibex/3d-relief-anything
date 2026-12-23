"""Extra passes of the browser check: slider timing and the page without WebGL.

Usage: imported by ``ui_check.py``.
"""
from __future__ import annotations

import os  # load of the machine
import statistics  # median of the timings
import time  # timings
from pathlib import Path  # screenshots

BUILD_TIMEOUT_MS = 600_000  # a real build of all variants may take minutes
MEASUREMENTS = 7  # slider releases per timing
# True once the page has taken over another model.
SURFACES_ABOVE = (
    "n => Number(document.getElementById('canvas-box').dataset.surfaces) > n"
)


def measure(run: Run, url: str) -> None:
    """Time from a released slider to the model on screen.

    Args:
        run: Fresh pass.
        url: Server address.

    Returns:
        Nothing; the figures are printed.
    """
    run.open_example(url)
    page = run.page
    load = os.getloadavg()[0]
    for selector, label in (("#size", "size"), ("#margin", "border")):
        times = []
        page.focus(selector)
        for _ in range(MEASUREMENTS):
            before = run.surfaces_done()
            started = time.perf_counter()
            page.keyboard.press("ArrowRight")
            page.wait_for_function(
                SURFACES_ABOVE,
                arg=before,
                polling="raf",
            )
            times.append((time.perf_counter() - started) * 1000)
        print(
            f"slider release -> new model ({label}): median "
            f"{statistics.median(times):.0f} ms, max {max(times):.0f} ms, "
            f"load {load:.1f} on {os.cpu_count()} CPUs, {MEASUREMENTS} runs"
        )


def without_webgl(browser_type, launch: dict, url: str, out: Path) -> list[str]:
    """Check that everything else works when the browser has no 3D.

    Args:
        browser_type: Playwright chromium.
        launch: Launch options.
        url: Server address.
        out: Screenshot folder.

    Returns:
        Error messages, empty on success.
    """
    browser = browser_type.launch(**launch, args=["--disable-3d-apis"])
    page = browser.new_page(locale="de-DE", viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.wait_for_selector("body[data-ready]")
    page.click('[data-example="logo"]')
    # The flat picture stands in for the model.
    page.wait_for_selector("#flat-view[src]")
    page.wait_for_function(
        "() => document.getElementById('canvas-box').dataset.busy === 'false'"
    )
    if page.is_visible("#viewer-canvas") or not page.is_visible("#no-webgl"):
        errors.append("fallback not shown")
    picture = page.get_attribute("#flat-view", "src")
    page.click("#margin-more")
    page.wait_for_function(
        "old => document.getElementById('flat-view').src !== old", arg=picture
    )
    page.screenshot(path=out / "no-webgl.png")
    page.click("#start-build")
    page.wait_for_selector("#result:not([hidden])", timeout=BUILD_TIMEOUT_MS)
    if not page.get_attribute("#download-best", "href").startswith("api/jobs/"):
        errors.append("no recommended download")
    browser.close()
    return errors

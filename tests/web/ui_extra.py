"""Helpers of the browser check: fake server, slider timing, page without WebGL.

Usage: imported by ``ui_check.py``.
"""
from __future__ import annotations

import os  # load of the machine
import socket  # free port
import statistics  # median of the timings
import subprocess  # server process
import sys  # interpreter of the server
import time  # server start and timings
import urllib.request  # server start
from pathlib import Path  # screenshots

SERVER = Path(__file__).parent / "fake_server.py"  # app with fakes
BUILD_TIMEOUT_MS = 600_000  # a real build of all variants may take minutes
MEASUREMENTS = 7  # slider releases per timing
# True once the page has taken over another model.
SURFACES_ABOVE = (
    "n => Number(document.getElementById('canvas-box').dataset.surfaces) > n"
)


def number(text: str) -> float:
    """Read a value as the German page writes it.

    Args:
        text: Content of a value field.

    Returns:
        The number.
    """
    return float(text.replace(",", "."))


def start_server(
    data_dir: Path, photo_ai: bool = False, environment: dict | None = None
) -> tuple[subprocess.Popen, str]:
    """Run the fake server on a free port.

    Args:
        data_dir: Data folder.
        photo_ai: Offer the (fake) subject cut-out.
        environment: Variables of the server process, default the own ones.

    Returns:
        (process, base URL).
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # The server runs like a user would run it.
    command = [sys.executable, str(SERVER), "--port", str(port)]
    command += ["--data-dir", str(data_dir), *(["--photo-ai"] if photo_ai else [])]
    process = subprocess.Popen(command, env=environment)  # noqa: S603
    url = f"http://127.0.0.1:{port}/"
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{url}api/health", timeout=1)  # noqa: S310
            return process, url
        except OSError:
            time.sleep(0.1)
    process.kill()
    raise RuntimeError("server did not start")


def measure(run, url: str) -> None:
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
    # One slider that moves the plate size, one its border.
    for selector, label in (("#size", "size"), ("#margin", "border")):
        times = []
        page.focus(selector)
        for _ in range(MEASUREMENTS):
            # Count the answers so far.
            before = run.surfaces_done()
            started = time.perf_counter()
            page.keyboard.press("ArrowRight")
            page.wait_for_function(
                SURFACES_ABOVE,
                arg=before,
                polling="raf",
            )
            # From key release to the model on the page.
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
    # A script error would break the downloads.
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
    # Remember the picture before the change.
    picture = page.get_attribute("#flat-view", "src")
    page.click("#margin-more")
    page.wait_for_function(
        "old => document.getElementById('flat-view').src !== old", arg=picture
    )
    page.screenshot(path=out / "no-webgl.png")
    # Building works without 3D as well.
    page.click("#start-build")
    page.wait_for_selector("#result:not([hidden])", timeout=BUILD_TIMEOUT_MS)
    if not page.get_attribute("#download-best", "href").startswith("api/jobs/"):
        errors.append("no recommended download")
    # Own browser ends here.
    browser.close()
    return errors

"""Drive the interface in a real headless browser and check what users rely on.

Usage: ``uv run --with playwright==1.63.0 python tests/web/ui_check.py --out DIR``
(``--chromium PATH`` uses an installed browser, ``--url`` a running server,
``--measure`` also times the way from a released slider to the new model).
Goes by keyboard from an example to the download, checks contrast, sizes,
covered controls, the main button, console errors, both languages and the
fallback without WebGL, and writes screenshots into DIR.
"""
from __future__ import annotations

import argparse  # output folder and browser path
import os  # load of the machine
import socket  # free port
import statistics  # median of the timings
import subprocess  # server process
import sys  # interpreter and exit status
import tempfile  # server data
import time  # server start and timings
import urllib.request  # server start
from pathlib import Path  # screenshots

from playwright.sync_api import sync_playwright  # browser
from ui_audit import AUDIT, COVERED, HEIGHTS, MAIN_VISIBLE

SERVER = Path(__file__).parent / "fake_server.py"  # app with fakes
MAX_TABS = 120  # keyboard walk before giving up
BUILD_TIMEOUT_MS = 600_000  # a real build of all variants may take minutes
MEASUREMENTS = 7  # slider releases per timing
GPU = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
# Viewport, device scale and colour scheme of every pass.
VIEWS = {
    "desktop-dark": ((1280, 900), 1, "dark"),
    "desktop-light": ((1280, 900), 1, "light"),
    "phone-dark": ((390, 844), 2, "dark"),
    # 200 % browser zoom halves the CSS pixels of a 1280 x 900 window.
    "zoom200-light": ((640, 450), 2, "light"),
}


def start_server(data_dir: Path) -> tuple[subprocess.Popen, str]:
    """Run the fake server on a free port.

    Args:
        data_dir: Data folder.

    Returns:
        (process, base URL).
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # The server runs like a user would run it.
    command = [sys.executable, str(SERVER), "--port", str(port)]
    process = subprocess.Popen([*command, "--data-dir", str(data_dir)])  # noqa: S603
    url = f"http://127.0.0.1:{port}/"
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{url}api/health", timeout=1)  # noqa: S310
            return process, url
        except OSError:
            time.sleep(0.1)
    process.kill()
    raise RuntimeError("server did not start")


class Run:
    """One pass from the start page to the download in one viewport."""

    def __init__(self, page, name: str, out: Path) -> None:
        """Remember the page and collect its errors and requests.

        Args:
            page: Browser page.
            name: Pass name for screenshots.
            out: Screenshot folder.

        Returns:
            Nothing.
        """
        self.page, self.name, self.out = page, name, out
        self.errors: list[str] = []
        self.findings: list[str] = []
        self.surfaces: list[dict] = []  # request bodies of the surface route
        # Worst values over all states.
        self.lowest, self.smallest = 99.0, 999.0
        page.on("console", self._on_console)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.on("response", self._on_response)
        page.on("request", self._on_request)

    def _on_request(self, request) -> None:
        """Keep the settings the page asks the server to show.

        Args:
            request: Outgoing request.

        Returns:
            Nothing.
        """
        if request.url.endswith("/surface"):
            self.surfaces.append(request.post_data_json["request"])

    def _on_response(self, response) -> None:
        """Keep the body of refused requests, which names the reason.

        Args:
            response: Server answer.

        Returns:
            Nothing.
        """
        # A replaced preview request is part of normal slider use.
        if response.status >= 400 and response.status != 409:
            self.errors.append(f"{response.status} {response.url}: {response.text()}")

    def _on_console(self, message) -> None:
        """Keep errors and warnings of the console.

        Args:
            message: Console message.

        Returns:
            Nothing.
        """
        text = message.text
        # Software GL reports its own slowness; 409 is the replaced request.
        harmless = "GPU stall" in text or "409 (Conflict)" in text
        if message.type in ("error", "warning") and not harmless:
            self.errors.append(f"{message.type}: {text}")

    def check(self, step: str) -> None:
        """Audit the visible page and take a screenshot of the window.

        Args:
            step: Label of the state.

        Returns:
            Nothing.
        """
        self.page.wait_for_timeout(300)
        audit = self.page.evaluate(AUDIT)
        self.lowest = min(self.lowest, audit["lowest"])
        self.smallest = min(self.smallest, audit["smallest"])
        for text in audit["problems"] + audit["small"]:
            self.findings.append(f"{step}: {text}")
        if audit["overflow"] > 0:
            # Horizontal scrolling would hide content.
            self.findings.append(f"{step}: overflows by {audit['overflow']} px")
        # CSS pixels keep the pictures small.
        self.page.screenshot(path=self.out / f"{self.name}-{step}.png", scale="css")

    def check_main(self, step: str) -> None:
        """The main button must be in the window and free.

        Args:
            step: Label of the state.

        Returns:
            Nothing.
        """
        problem = self.page.evaluate(MAIN_VISIBLE)
        if problem:
            self.findings.append(f"{step}: {problem}")

    def tab_to(self, selector: str) -> None:
        """Press Tab until the wanted control has the focus; none may be covered.

        Args:
            selector: CSS selector of the control.

        Returns:
            Nothing.

        Raises:
            AssertionError: The control cannot be reached by keyboard.
        """
        matches = "s => document.activeElement?.matches(s) ?? false"
        for _ in range(MAX_TABS):
            if self.page.evaluate(matches, selector):
                return
            self.page.keyboard.press("Tab")
            # One frame for the page to scroll the control free.
            self.page.wait_for_timeout(30)
            covered = self.page.evaluate(COVERED)
            if covered and covered not in self.findings:
                self.findings.append(covered)
        raise AssertionError(f"not reachable by keyboard: {selector}")

    def press(self, key: str, times: int = 1) -> None:
        """Press a key a number of times.

        Args:
            key: Playwright key name.
            times: Repetitions.

        Returns:
            Nothing.
        """
        for _ in range(times):
            self.page.keyboard.press(key)

    def surfaces_done(self) -> int:
        """Count the models the page has taken over.

        Returns:
            Number of answers.
        """
        return int(self.page.get_attribute("#canvas-box", "data-surfaces") or 0)

    def settle(self, above: int = -1) -> None:
        """Wait until the model shows the current settings.

        Args:
            above: Wait for more answers than this.

        Returns:
            Nothing.
        """
        self.page.wait_for_function(
            """n => { const box = document.getElementById('canvas-box');
              return box.dataset.busy === 'false' && Number(box.dataset.surfaces) > n }""",
            arg=above,
            timeout=60_000,
        )
        # One frame for the picture itself.
        self.page.wait_for_timeout(150)

    def model_picture(self) -> bytes:
        """What the canvas shows now.

        Returns:
            PNG bytes.
        """
        return self.page.locator("#canvas-box").screenshot()

    def open_example(self, url: str) -> None:
        """Start with one key press on an example drawing.

        Args:
            url: Server address.

        Returns:
            Nothing.
        """
        page = self.page
        page.goto(url)
        page.wait_for_selector("body[data-ready]")
        self.check("1-start")
        self.tab_to('[data-example="coat-of-arms"]')
        self.press("Enter")
        page.wait_for_selector("#workspace:not([hidden])")
        self.settle(0)
        self.check("2-workspace")
        self.check_main("workspace")

    def use_sliders(self) -> None:
        """Arrow keys change the request and the model.

        Returns:
            Nothing.
        """
        page = self.page
        self.tab_to("#size")
        before, picture = self.surfaces_done(), page.inner_text("#size-info")
        self.press("ArrowRight", 10)
        self.settle(before)
        assert self.surfaces[-1]["long_sides_mm"] == [170], self.surfaces[-1]
        assert page.input_value("#size-value") == "170"
        assert page.inner_text("#size-info") != picture, "size did not reach the model"
        assert page.get_attribute("#size", "aria-valuetext") == "170 Millimeter"
        self.check_main("size slider")
        self.tab_to("#height")
        before, shot = self.surfaces_done(), self.model_picture()
        height = float(page.input_value("#height-value"))
        # The height is computed in the browser, before any answer.
        self.press("ArrowRight", 8)
        assert float(page.input_value("#height-value")) > height
        page.wait_for_timeout(100)
        assert self.model_picture() != shot, "relief height did not change the model"
        self.settle(before)
        assert self.surfaces[-1]["relief_scale"] > 1.5, self.surfaces[-1]
        self.check("2-sliders")
        self.check_main("height slider")

    def use_undo(self) -> None:
        """Ctrl+Z takes the last change back.

        Returns:
            Nothing.
        """
        page = self.page
        scale = self.surfaces[-1]["relief_scale"]
        before = self.surfaces_done()
        self.press("Control+z")
        self.settle(before)
        assert self.surfaces[-1]["relief_scale"] < scale, "undo changed nothing"
        assert page.evaluate("document.activeElement.id") == "height"

    def use_views_and_colours(self) -> None:
        """Switch the variant and edit the colours by keyboard.

        Returns:
            Nothing.
        """
        page = self.page
        self.tab_to("#view-swap")
        before = self.surfaces_done()
        self.press("ArrowRight")
        self.settle(before)
        assert page.is_checked("#view-parts")
        self.check("3-parts")
        self.tab_to("#viewer-canvas")
        view = page.get_attribute("#viewer-canvas", "data-view")
        for key in ("ArrowRight", "ArrowDown", "+"):
            self.press(key)
        page.wait_for_timeout(200)
        assert page.get_attribute("#viewer-canvas", "data-view") != view
        self.tab_to("#view-reset")
        self.press("Enter")
        count = page.locator("#colour-list > li").count()
        self.tab_to("#colour-list button")
        self.press("Enter")
        page.wait_for_selector("#colour-options:not([hidden])")
        self.tab_to("#colour-up")
        self.press("Enter")
        # The focus stays with the moved colour's buttons.
        assert page.evaluate("document.activeElement.id") in ("colour-up", "colour-down")
        self.check("3-colours")
        self.check_main("colour options")
        if count > 2:
            self.tab_to("#colour-merge")
            self.press("Enter")
            assert page.locator("#colour-list > li").count() == count - 1
        self.settle()
        self.tab_to("#more summary")
        self.press("Enter")
        self.check("3-more")
        self.check_main("more")

    def build_and_download(self) -> None:
        """Build all variants and save the recommended file and the ZIP.

        Returns:
            Nothing.
        """
        page = self.page
        self.tab_to("#start-build")
        self.press("Enter")
        page.wait_for_selector("#progress-box:not([hidden]), #result:not([hidden])")
        self.check_main("building")
        page.wait_for_selector("#result:not([hidden])", timeout=BUILD_TIMEOUT_MS)
        page.wait_for_function("() => document.activeElement?.id === 'result-heading'")
        self.check("4-download")
        self.check_main("download")
        for selector in ("#download-best", "#download-all"):
            self.tab_to(selector)
            with page.expect_download() as download:
                self.press("Enter")
            name = download.value.suggested_filename
            assert name.startswith("coat-of-arms_"), name

    def switch_language(self) -> None:
        """The language switch rewrites static and generated texts.

        Returns:
            Nothing.
        """
        page = self.page
        page.click("[data-language='en']")
        assert page.inner_text("#start-build") in ("Make print files", "Make them again")
        assert page.inner_text("label[for=size]") == "Size"
        self.settle()
        self.check("5-english")
        page.click("[data-language='de']")
        assert page.inner_text("label[for=size]") == "Größe"

    def walk(self, url: str) -> None:
        """The whole journey.

        Args:
            url: Server address.

        Returns:
            Nothing.
        """
        self.open_example(url)
        self.use_sliders()
        self.use_undo()
        self.use_views_and_colours()
        self.build_and_download()
        self.switch_language()

    def heights(self) -> list[int]:
        """Page height and height of the control column.

        Returns:
            Two numbers in CSS pixels.
        """
        return self.page.evaluate(HEIGHTS)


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
                "n => Number(document.getElementById('canvas-box').dataset.surfaces) > n",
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


def one_pass(browser, name: str, url: str, out: Path) -> bool:
    """Run one viewport and print its result.

    Args:
        browser: Launched browser.
        name: Key of VIEWS.
        url: Server address.
        out: Screenshot folder.

    Returns:
        True when something was found.
    """
    size, scale, scheme = VIEWS[name]
    context = browser.new_context(
        viewport={"width": size[0], "height": size[1]},
        device_scale_factor=scale,
        color_scheme=scheme,
        locale="de-DE",
        accept_downloads=True,
    )
    run = Run(context.new_page(), name, out)
    try:
        run.walk(url)
    except Exception:
        # Show what the browser saw before the walk stopped.
        print(f"{name} stopped; findings: {run.findings} console: {run.errors}")
        run.page.screenshot(path=out / f"{name}-failed.png")
        raise
    page_height, column_height = run.heights()
    print(
        f"{name}: contrast >= {run.lowest:.1f}, text >= {run.smallest:.1f} px, "
        f"page height {page_height} px (controls {column_height} px), "
        f"{len(run.findings)} findings, {len(run.errors)} errors"
    )
    for line in run.findings + run.errors:
        print(f"  {line}")
    context.close()
    return bool(run.findings or run.errors)


def main() -> int:
    """Run all passes.

    Returns:
        0 when nothing was found, else 1.
    """
    parser = argparse.ArgumentParser(description="browser check of the interface")
    parser.add_argument("--out", type=Path, required=True, help="screenshot folder")
    parser.add_argument("--chromium", help="path of an installed Chromium")
    parser.add_argument("--url", help="check a running server instead of the fakes")
    parser.add_argument("--measure", action="store_true", help="time the sliders")
    parser.add_argument("--view", choices=VIEWS, action="append", help="only these")
    arguments = parser.parse_args()
    arguments.out.mkdir(parents=True, exist_ok=True)
    launch = {"executable_path": arguments.chromium} if arguments.chromium else {}
    failed = False
    with tempfile.TemporaryDirectory() as work, sync_playwright() as playwright:
        # A given server is checked as it is, for example with the real engine.
        process, url = None, arguments.url
        if not url:
            process, url = start_server(Path(work) / "data")
        try:
            browser = playwright.chromium.launch(**launch, args=GPU)
            for name in arguments.view or VIEWS:
                failed = one_pass(browser, name, url, arguments.out) or failed
            if arguments.measure:
                page = browser.new_page(locale="de-DE")
                measure(Run(page, "measure", arguments.out), url)
            browser.close()
            errors = without_webgl(playwright.chromium, launch, url, arguments.out)
            print(f"without WebGL: {len(errors)} errors {errors}")
            failed = failed or bool(errors)
        finally:
            # An own server must end with the check.
            if process:
                process.terminate()
                process.wait(20)
    return int(failed)


if __name__ == "__main__":
    # Exit status for CI.
    sys.exit(main())

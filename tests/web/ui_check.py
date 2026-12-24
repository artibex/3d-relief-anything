"""Drive the interface in a real headless browser and check what users rely on.

Usage: ``uv run --with playwright==1.63.0 python tests/web/ui_check.py --out DIR``
(``--feature off|on`` checks only one kind of server,
``--chromium PATH`` uses an installed browser, ``--url`` a running server,
``--measure`` also times the way from a released slider to the new model).
Goes by keyboard from an example to the download, checks contrast, sizes,
covered controls, the main button, console errors, both languages and the
fallback without WebGL, and writes screenshots into DIR.
"""
from __future__ import annotations

import argparse  # output folder and browser path
import sys  # interpreter and exit status
import tempfile  # server data
from pathlib import Path  # screenshots

from playwright.sync_api import sync_playwright  # browser
from ui_audit import (
    AUDIT,
    COVERED,
    GPU,
    HEIGHTS,
    MAIN_VISIBLE,
    MAX_TABS,
    SETTLED,
    VIEWS,
)
from ui_extra import BUILD_TIMEOUT_MS, measure, number, start_server, without_webgl
from ui_limits import limits_and_hints
from ui_subject import feature_walk, server_environment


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
        # Lets the walk check what the server was asked.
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
        # Worst value of all states.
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
        # The walk would otherwise loop for ever.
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
        self.page.wait_for_function(SETTLED, arg=above, timeout=60_000)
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
        # The start page before any input.
        self.check("1-start")
        self.tab_to('[data-example="coat-of-arms"]')
        self.press("Enter")
        page.wait_for_selector("#workspace:not([hidden])")
        # Wait for the first model.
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
        # Ten steps of one millimetre.
        self.press("ArrowRight", 10)
        self.settle(before)
        assert self.surfaces[-1]["long_sides_mm"] == [170], self.surfaces[-1]
        assert page.input_value("#size-value") == "170"
        # The answer changed the size shown on the model.
        assert page.inner_text("#size-info") != picture, "size did not reach the model"
        assert page.get_attribute("#size", "aria-valuetext") == "170 Millimeter"
        self.check_main("size slider")
        self.tab_to("#height")
        # State before the change.
        before, shot = self.surfaces_done(), self.model_picture()
        height = number(page.input_value("#height-value"))
        # The height is computed in the browser, before any answer.
        self.press("ArrowRight", 8)
        assert number(page.input_value("#height-value")) > height
        page.wait_for_timeout(100)
        assert self.model_picture() != shot, "relief height did not change the model"
        # The server then confirms the estimate.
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
        # Undo the last slider change.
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
        # Next radio button of the switch.
        self.press("ArrowRight")
        self.settle(before)
        assert page.is_checked("#view-parts")
        self.check("3-parts")
        # Turn, tilt and zoom without a mouse.
        self.tab_to("#viewer-canvas")
        view = page.get_attribute("#viewer-canvas", "data-view")
        for key in ("ArrowRight", "ArrowDown", "+"):
            self.press(key)
        # Drawing happens in the next frame.
        page.wait_for_timeout(200)
        assert page.get_attribute("#viewer-canvas", "data-view") != view
        self.tab_to("#view-reset")
        self.press("Enter")
        # Colours before editing.
        count = page.locator("#colour-list > li").count()
        self.tab_to("#colour-list button")
        self.press("Enter")
        page.wait_for_selector("#colour-options:not([hidden])")
        # Reorder the opened colour.
        self.tab_to("#colour-up")
        self.press("Enter")
        # The focus stays with the moved colour's buttons.
        focused = page.evaluate("document.activeElement.id")
        assert focused in ("colour-up", "colour-down"), focused
        self.check("3-colours")
        self.check_main("colour options")
        # Two colours cannot be merged further.
        if count > 2:
            self.tab_to("#colour-merge")
            self.press("Enter")
            assert page.locator("#colour-list > li").count() == count - 1
        # Let the model catch up.
        self.settle()
        self.tab_to("#more summary")
        self.press("Enter")
        self.check("3-more")
        # Opening "more" must not move the button away.
        self.check_main("more")

    def build_and_download(self) -> None:
        """Build all variants and save the recommended file and the ZIP.

        Returns:
            Nothing.
        """
        page = self.page
        self.tab_to("#start-build")
        self.press("Enter")
        # A fast build may be done already.
        page.wait_for_selector("#progress-box:not([hidden]), #result:not([hidden])")
        self.check_main("building")
        page.wait_for_selector("#result:not([hidden])", timeout=BUILD_TIMEOUT_MS)
        page.wait_for_function("() => document.activeElement?.id === 'result-heading'")
        # Picture of the download area.
        self.check("4-download")
        self.check_main("download")
        for selector in ("#download-best", "#download-all"):
            self.tab_to(selector)
            # Keyboard download.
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
        page.click("#language")
        button = page.inner_text("#start-build")
        # The button text follows the language.
        assert button in ("Make print files", "Make them again"), button
        assert page.inner_text("label[for=size]") == "Size"
        self.settle()
        self.check("5-english")
        # Switch back to German.
        page.click("#language")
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
        # Then variant, camera and colours.
        self.use_views_and_colours()
        self.build_and_download()
        self.switch_language()

    def heights(self) -> list[int]:
        """Page height and height of the control column.

        Returns:
            Two numbers in CSS pixels.
        """
        return self.page.evaluate(HEIGHTS)


def one_pass(browser, name: str, url: str, out: Path, walk=Run.walk) -> bool:
    """Run one viewport and print its result.

    Args:
        browser: Launched browser.
        name: Key of VIEWS.
        url: Server address.
        out: Screenshot folder.
        walk: Journey to check, called as walk(run, url).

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
        walk(run, url)
    except Exception:
        # Show what the browser saw before the walk stopped.
        print(f"{name} stopped; findings: {run.findings} console: {run.errors}")
        run.page.screenshot(path=out / f"{name}-failed.png")
        raise
    page_height, column_height = run.heights()
    # One summary line per viewport.
    print(
        f"{name}: contrast >= {run.lowest:.1f}, text >= {run.smallest:.1f} px, "
        f"page height {page_height} px (controls {column_height} px), "
        f"{len(run.findings)} findings, {len(run.errors)} errors"
    )
    for line in run.findings + run.errors:
        print(f"  {line}")
    context.close()
    # Anything found fails the run.
    return bool(run.findings or run.errors)


def main() -> int:
    """Run all passes.

    Returns:
        0 when nothing was found, else 1.
    """
    parser = argparse.ArgumentParser(description="browser check of the interface")
    parser.add_argument("--out", type=Path, required=True, help="screenshot folder")
    parser.add_argument("--chromium", help="path of an installed Chromium")
    # Both switches change what is checked.
    parser.add_argument("--url", help="check a running server instead of the fakes")
    parser.add_argument("--measure", action="store_true", help="time the sliders")
    parser.add_argument("--view", choices=VIEWS, action="append", help="only these")
    parser.add_argument("--feature", choices=("off", "on"), help="default both")
    # Everything the walk can be told.
    arguments = parser.parse_args()
    # Screenshots go where the caller wants.
    arguments.out.mkdir(parents=True, exist_ok=True)
    launch, failed = {}, False
    # Without the option Playwright uses its own browser.
    if arguments.chromium:
        launch["executable_path"] = arguments.chromium
    # A given server is checked as it is, for example with the real engine.
    features = ["off"] if arguments.url else ["off", "on"]
    with tempfile.TemporaryDirectory() as work, sync_playwright() as playwright:
        for feature in [arguments.feature] if arguments.feature else features:
            process, url = None, arguments.url
            out = arguments.out / f"photo-ai-{feature}"
            out.mkdir(exist_ok=True)
            # One server per state of the feature.
            if not url:
                data, environment = Path(work) / feature, server_environment(Path(work))
                process, url = start_server(data, feature == "on", environment)
            try:
                print(f"--- photo AI {feature}")
                browser = playwright.chromium.launch(**launch, args=GPU)
                # Besides the old journey, the one of this feature state.
                extra = [feature_walk(feature, Path(work)), limits_and_hints]
                # A running server knows nothing of the fakes' faults and hints.
                extra = [] if arguments.url else extra
                for name in arguments.view or VIEWS:
                    for walk in (Run.walk, *extra):
                        failed = one_pass(browser, name, url, out, walk) or failed
                # Timing runs in its own page.
                if arguments.measure:
                    page = browser.new_page(locale="de-DE")
                    measure(Run(page, "measure", out), url)
                browser.close()
                # Separate browser without 3D.
                errors = without_webgl(playwright.chromium, launch, url, out)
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

"""Drive the interface in a real headless browser and check what users rely on.

Usage: ``uv run --with playwright==1.63.0 python tests/web/ui_check.py --out DIR``
(``--chromium PATH`` uses an installed browser, ``--url`` a running server).
Checks the three steps by keyboard only, text contrast, type size, overflow,
console errors, both languages and the fallback without WebGL; writes
screenshots into DIR.
"""
from __future__ import annotations

import argparse  # output folder and browser path
import socket  # free port
import subprocess  # server process
import sys  # interpreter and exit status
import tempfile  # server data
import time  # server start
import urllib.request  # server start
from pathlib import Path  # screenshots

from PIL import Image, ImageDraw  # test logo
from playwright.sync_api import sync_playwright  # browser

SERVER = Path(__file__).parent / "fake_server.py"  # app with fakes
MIN_CONTRAST = 7.0  # WCAG AAA for text
MIN_FONT_PX = 18.0  # smallest text
MIN_TARGET_PX = 44.0  # smallest button height
MAX_TABS = 200  # keyboard walk before giving up
# Viewport, device scale and colour scheme of every pass.
VIEWS = {
    "desktop-dark": ((1280, 900), 1, "dark"),
    "desktop-light": ((1280, 900), 1, "light"),
    "phone-dark": ((390, 844), 2, "dark"),
    # 200 % browser zoom halves the CSS pixels of a 1280 x 900 window.
    "zoom200-light": ((640, 450), 2, "light"),
}
# Lists every visible text with its contrast and size.
AUDIT = """() => {
  const channels = (colour) => (colour.match(/[\\d.]+/g) || []).map(Number);
  const luminance = ([r, g, b]) => [r, g, b].map((v) => v / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const background = (node) => {
    for (; node; node = node.parentElement) {
      const colour = channels(getComputedStyle(node).backgroundColor);
      if (colour.length === 3 || colour[3] > 0) return colour;
    }
    return channels(getComputedStyle(document.body).backgroundColor);
  };
  const problems = [];
  let lowest = 99, smallest = 999, count = 0;
  for (const node of document.querySelectorAll("body *")) {
    const own = [...node.childNodes]
      .some((c) => c.nodeType === 3 && c.textContent.trim());
    const form = node.matches("select, input[type=text], input[type=number]");
    const box = node.getBoundingClientRect();
    if (!(own || form) || box.width < 2 || box.height < 2) continue;
    const skipped = ".visually-hidden, .skip-link, option, [hidden], noscript";
    if (node.closest(skipped)) continue;
    if (!node.checkVisibility()) continue;
    const style = getComputedStyle(node);
    const pair = [luminance(channels(style.color)), luminance(background(node))].sort();
    const ratio = (pair[1] + 0.05) / (pair[0] + 0.05);
    const size = parseFloat(style.fontSize);
    count += 1; lowest = Math.min(lowest, ratio); smallest = Math.min(smallest, size);
    const label = node.textContent.trim().slice(0, 30);
    if (ratio < 7 || size < 17.9) problems.push(
      `${node.tagName} "${label}" ${ratio.toFixed(1)} ${size}`);
  }
  const small = [...document.querySelectorAll("button, a.button, select, summary")]
    .filter((n) => n.checkVisibility() && n.getBoundingClientRect().height < 43.5)
    .map((n) => `${n.tagName} ${n.textContent.trim().slice(0, 30)}`);
  const overflow = document.documentElement.scrollWidth - window.innerWidth;
  return { problems, lowest, smallest, count, small, overflow };
}"""


def make_logo(path: Path) -> Path:
    """Draw the test logo.

    Args:
        path: Target PNG.

    Returns:
        The path.
    """
    image = Image.new("RGBA", (600, 600), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    pen.ellipse((30, 30, 570, 570), fill=(20, 40, 120))
    # Shapes in clearly different colours.
    pen.polygon([(300, 90), (500, 430), (100, 430)], fill=(250, 196, 0))
    pen.rectangle((230, 300, 370, 430), fill=(240, 240, 240))
    pen.ellipse((270, 190, 330, 250), fill=(200, 30, 30))
    image.save(path)
    # The caller uploads this file.
    return path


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


def tab_to(page, selector: str) -> None:
    """Press Tab until the wanted control has the focus.

    Args:
        page: Browser page.
        selector: CSS selector of the control.

    Returns:
        Nothing.

    Raises:
        AssertionError: The control cannot be reached by keyboard.
    """
    for _ in range(MAX_TABS):
        if page.evaluate("s => document.activeElement?.matches(s) ?? false", selector):
            return
        # Walk the tab order.
        page.keyboard.press("Tab")
    raise AssertionError(f"not reachable by keyboard: {selector}")


class Run:
    """One pass through the three steps in one viewport."""

    def __init__(self, page, name: str, out: Path) -> None:
        """Remember the page and collect its errors.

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
        # Worst values over all states.
        self.lowest, self.smallest = 99.0, 999.0
        page.on("console", self._on_console)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.on("response", self._on_response)
        # Listening from the start avoids a race with the first key press.
        self.choosers: list = []
        page.on("filechooser", lambda chooser: self.choosers.append(chooser))

    def _on_response(self, response) -> None:
        """Keep the body of refused requests, which names the reason.

        Args:
            response: Server answer.

        Returns:
            Nothing.
        """
        if response.status >= 400:
            self.errors.append(f"{response.status} {response.url}: {response.text()}")

    def _on_console(self, message) -> None:
        """Keep errors and warnings of the console.

        Args:
            message: Console message.

        Returns:
            Nothing.
        """
        if message.type in ("error", "warning"):
            self.errors.append(f"{message.type}: {message.text}")

    def check(self, step: str, full_page: bool = True) -> None:
        """Audit the visible page and take a screenshot.

        Args:
            step: Label of the state.
            full_page: Capture beyond the viewport.

        Returns:
            Nothing.
        """
        self.page.wait_for_timeout(300)
        audit = self.page.evaluate(AUDIT)
        self.lowest = min(self.lowest, audit["lowest"])
        # Collect what breaks the rules.
        self.smallest = min(self.smallest, audit["smallest"])
        for text in audit["problems"] + audit["small"]:
            self.findings.append(f"{step}: {text}")
        if audit["overflow"] > 0:
            # Horizontal scrolling would hide content.
            self.findings.append(f"{step}: overflows by {audit['overflow']} px")
        path = self.out / f"{self.name}-{step}.png"
        # CSS pixels keep tall pages below the texture limit of software GL.
        self.page.screenshot(path=path, full_page=full_page, scale="css")

    def walk(self, url: str, logo: Path) -> None:
        """Upload, adjust, build and download using the keyboard only.

        Args:
            url: Server address.
            logo: Image to upload.

        Returns:
            Nothing.
        """
        page = self.page
        page.goto(url)
        page.wait_for_selector("#printer option", state="attached")
        # Step 1 before any input.
        self.check("1-choose")
        tab_to(page, "#choose-file")
        page.keyboard.press("Enter")
        for _ in range(50):
            # The chooser event arrives shortly after the key.
            if self.choosers:
                break
            page.wait_for_timeout(100)
        assert self.choosers, "Enter did not open the file chooser"
        # Choosing the file starts the upload.
        self.choosers[0].set_files(logo)
        page.wait_for_selector("#image-after[src]")
        page.wait_for_function("() => document.activeElement?.id === 'heading-2'")
        self.check("2-colours")
        # What is visible without scrolling.
        self.check("2-window", full_page=False)
        self._adjust()
        tab_to(page, "#start-build")
        page.keyboard.press("Enter")
        # The fake build takes a few seconds.
        page.wait_for_selector("#result-box:not([hidden])", timeout=60_000)
        self.check("3-download")
        self._download()

    def _adjust(self) -> None:
        """Change variant, colours and size by keyboard.

        Returns:
            Nothing.
        """
        page = self.page
        # Arrow keys move within a radio group.
        tab_to(page, "#preview-swap")
        page.keyboard.press("ArrowDown")
        assert page.is_checked("#preview-parts")
        count = page.locator("#colour-list > li").count()
        # Reorder with a button.
        tab_to(page, "button[id$='-down']:not([disabled])")
        moved = page.evaluate("document.activeElement.id")
        page.keyboard.press("Enter")
        # The focus stays with the colour that was moved.
        focused = page.evaluate("document.activeElement.id")
        assert focused.split("-")[1] == moved.split("-")[1], (moved, focused)
        tab_to(page, "#colour-list button[aria-label$='…']")
        page.keyboard.press("Enter")
        # Merging removes one entry.
        assert page.locator("#colour-list > li").count() == count - 1
        tab_to(page, "#size-200")
        page.keyboard.press("Space")
        tab_to(page, "summary")
        # Opens the advanced settings.
        page.keyboard.press("Enter")
        page.wait_for_selector("#image-after[src]")
        page.wait_for_timeout(1500)
        self.check("2-adjusted")

    def _download(self) -> None:
        """Save the ZIP and open the 3D view by keyboard.

        Returns:
            Nothing.
        """
        page = self.page
        tab_to(page, "#download-all")
        with page.expect_download() as download:
            # Keyboard download of the archive.
            page.keyboard.press("Enter")
        assert download.value.suggested_filename == "logo_all.zip"
        tab_to(page, "#viewer-choices button")
        page.keyboard.press("Enter")
        # The canvas appears with the model.
        page.wait_for_selector("#viewer-stage:not([hidden])")
        tab_to(page, "#viewer-canvas")
        for key in ("ArrowRight", "ArrowDown", "+"):
            page.keyboard.press(key)
        # Turned, tilted and zoomed.
        self.check("3-viewer")
        page.locator("#viewer-canvas").screenshot(path=self.out / f"{self.name}-3d.png")
        # The language switch rewrites static and generated texts.
        page.click("[data-language='en']")
        assert page.inner_text("#heading-3") == "Download"
        self.check("3-english")
        page.click("[data-language='de']")
        # And back to German.
        assert page.inner_text("#heading-3") == "Herunterladen"


def without_webgl(browser_type, launch: dict, url: str, logo: Path) -> list[str]:
    """Check that the downloads work when the browser has no 3D.

    Args:
        browser_type: Playwright chromium.
        launch: Launch options.
        url: Server address.
        logo: Image to upload.

    Returns:
        Error messages, empty on success.
    """
    browser = browser_type.launch(**launch, args=["--disable-3d-apis"])
    page = browser.new_page(locale="en-GB")
    errors: list[str] = []
    # A script error would break the downloads.
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.wait_for_selector("#printer option", state="attached")
    page.set_input_files("#file-input", logo)
    # Same flow with the mouse.
    page.wait_for_selector("#image-after[src]")
    page.click("#start-build")
    page.wait_for_selector("#result-box:not([hidden])", timeout=60_000)
    page.click("#viewer-choices button")
    # The page explains why there is no 3D.
    page.wait_for_function(
        "() => document.getElementById('viewer-state').textContent.includes('WebGL')"
    )
    if not page.is_hidden("#viewer-stage"):
        errors.append("viewer stage visible without WebGL")
    browser.close()
    # An empty list means the fallback works.
    return errors


def main() -> int:
    """Run all passes.

    Returns:
        0 when nothing was found, else 1.
    """
    parser = argparse.ArgumentParser(description="browser check of the interface")
    parser.add_argument("--out", type=Path, required=True, help="screenshot folder")
    # Without a path Playwright uses its own download.
    parser.add_argument("--chromium", help="path of an installed Chromium")
    parser.add_argument("--url", help="check a running server instead of the fakes")
    # Screenshots go where the caller wants.
    arguments = parser.parse_args()
    arguments.out.mkdir(parents=True, exist_ok=True)
    launch = {"executable_path": arguments.chromium} if arguments.chromium else {}
    failed = False
    with tempfile.TemporaryDirectory() as work, sync_playwright() as playwright:
        logo = make_logo(Path(work) / "logo.png")
        # A given server is checked as it is, for example with the real engine.
        process, url = None, arguments.url
        if not url:
            process, url = start_server(Path(work) / "data")
        try:
            gpu = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
            browser = playwright.chromium.launch(**launch, args=gpu)
            for name, (size, scale, scheme) in VIEWS.items():
                context = browser.new_context(
                    viewport={"width": size[0], "height": size[1]},
                    device_scale_factor=scale,
                    color_scheme=scheme,
                    locale="de-DE",
                    accept_downloads=True,
                )
                run = Run(context.new_page(), name, arguments.out)
                try:
                    run.walk(url, logo)
                except Exception:
                    # Show what the browser saw before the walk stopped.
                    print(f"{name} stopped; console: {run.errors}")
                    run.page.screenshot(path=arguments.out / f"{name}-failed.png")
                    raise
                print(
                    f"{name}: contrast >= {run.lowest:.1f}, text >= {run.smallest:.1f}"
                    f" px, {len(run.findings)} findings, {len(run.errors)} errors"
                )
                # Print every finding for the report.
                for line in run.findings + run.errors:
                    print(f"  {line}")
                failed = failed or bool(run.findings or run.errors)
                context.close()
            # The WebGL check starts its own browser.
            browser.close()
            errors = without_webgl(playwright.chromium, launch, url, logo)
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

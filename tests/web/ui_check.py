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
from contextlib import contextmanager  # server for the time of its walks
from itertools import product  # every walk in every view
from pathlib import Path  # screenshots

from playwright.sync_api import sync_playwright  # browser
from ui_audit import GPU, VIEWS

# Server, timing and the walks that need their own modules.
from ui_extra import measure, start_server, without_webgl
from ui_limits import limits_and_hints
from ui_run import Run, one_pass
from ui_subject import feature_walk, server_environment


def parse_arguments() -> argparse.Namespace:
    """Read the command line.

    Returns:
        The options of the check.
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
    return parser.parse_args()


@contextmanager
def served(feature: str, given_url: str | None, work: Path):
    """Offer the server to check: the given one, else an own one with the fakes.

    Args:
        feature: "on" when the own server can cut out subjects.
        given_url: Address of a running server, or None.
        work: Scratch folder for the own server.

    Returns:
        Context with the address; an own server ends with it.
    """
    if given_url:
        yield given_url
        return
    # The fake model and its fault switch come with the environment.
    environment = server_environment(work)
    process, url = start_server(work / feature, feature == "on", environment)
    try:
        yield url
    finally:
        # An own server must end with the check.
        process.terminate()
        process.wait(20)


def check_server(playwright, arguments, url: str, out: Path, extra: list) -> bool:
    """Walk every view of one server, then the page without 3D.

    Args:
        playwright: Running Playwright.
        arguments: Options of the check.
        url: Server address.
        out: Screenshot folder.
        extra: Walks besides the old journey.

    Returns:
        True when something was found.
    """
    launch, failed = {}, False
    # Without the option Playwright uses its own browser.
    if arguments.chromium:
        launch["executable_path"] = arguments.chromium
    browser = playwright.chromium.launch(**launch, args=GPU)
    # The old journey first, then the extra ones, view by view.
    for name, walk in product(arguments.view or VIEWS, (Run.walk, *extra)):
        failed = one_pass(browser, name, url, out, walk) or failed
    # Timing runs in its own page.
    if arguments.measure:
        page = browser.new_page(locale="de-DE")
        measure(Run(page, "measure", out), url)
    browser.close()
    # Separate browser without 3D.
    errors = without_webgl(playwright.chromium, launch, url, out)
    print(f"without WebGL: {len(errors)} errors {errors}")
    return failed or bool(errors)


def main() -> int:
    """Run all passes.

    Returns:
        0 when nothing was found, else 1.
    """
    arguments = parse_arguments()
    # Screenshots go where the caller wants.
    arguments.out.mkdir(parents=True, exist_ok=True)
    # A given server is checked as it is, for example with the real engine.
    features = ["off"] if arguments.url else ["off", "on"]
    failed = False
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
        work = Path(folder)
        for feature in [arguments.feature] if arguments.feature else features:
            out = arguments.out / f"photo-ai-{feature}"
            out.mkdir(exist_ok=True)
            # One server per state of the feature.
            with served(feature, arguments.url, work) as url:
                print(f"--- photo AI {feature}")
                # Besides the old journey, the one of this feature state.
                extra = [feature_walk(feature, work), limits_and_hints]
                # A running server knows nothing of the fakes' faults and hints.
                extra = [] if arguments.url else extra
                failed = check_server(playwright, arguments, url, out, extra) or failed
    return int(failed)


if __name__ == "__main__":
    # Exit status for CI.
    sys.exit(main())

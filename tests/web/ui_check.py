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
from ui_audit import GPU, VIEWS

# Server, timing and the walks that need their own modules.
from ui_extra import measure, start_server, without_webgl
from ui_limits import limits_and_hints
from ui_run import Run, one_pass
from ui_subject import feature_walk, server_environment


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

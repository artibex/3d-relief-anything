"""Browser checks of "Cut out subject": with the model and without it.

Usage: imported by ``ui_check.py``; both walks take a fresh pass object (``Run``).
The model is the fake of ``fakes/fake_photo_ai.py``; its faults are switched by
the file named in FAKE_PHOTO_AI_FAULT_FILE.
"""
from __future__ import annotations

import io  # test photo in memory
import os  # environment of the server
from pathlib import Path  # fault file

from PIL import Image, ImageDraw  # test photo

RUN_DELAY_S = "4"  # long enough to look at the progress and to cancel
# Where things are on the page; equal numbers mean that nothing jumped.
LAYOUT = """() => ['#subject-box', '#warnings', '.colours', '#sliders-main']
  .map((s) => { const box = document.querySelector(s).getBoundingClientRect();
    const column = document.querySelector('.panel-scroll').scrollTop + window.scrollY;
    return [s, Math.round(box.top + column), Math.round(box.height)]; })
  .filter(([s]) => s !== '#warnings')"""
# True once the given button of the box is the visible one.
SHOWN = "id => !document.getElementById(id).classList.contains('off')"


def server_environment(work: Path) -> dict:
    """Settings of the fake model for a server with the feature.

    Args:
        work: Scratch folder of the check.

    Returns:
        Environment variables.
    """
    return {
        **os.environ,
        "FAKE_PHOTO_AI_DELAY": RUN_DELAY_S,
        "FAKE_PHOTO_AI_FAULT_FILE": str(work / "fault"),
    }


def photo_file() -> dict:
    """Draw an opaque photo with bright corners, a colour only the background has.

    Returns:
        File description for the file input.
    """
    image = Image.new("RGB", (800, 600), (40, 110, 60))
    pen = ImageDraw.Draw(image)
    # The fake keeps an oval in the middle, so the corners are cut away.
    for left, top in ((0, 0), (650, 0), (0, 500), (650, 500)):
        pen.rectangle((left, top, left + 149, top + 99), (200, 200, 190))
    pen.ellipse((250, 150, 550, 450), (200, 30, 30))
    buffer = io.BytesIO()
    # Encoded like a file the user would choose.
    image.save(buffer, "PNG")
    return {"name": "photo.png", "mimeType": "image/png", "buffer": buffer.getvalue()}


def open_photo(run, url: str) -> None:
    """Load the page and upload the photo.

    Args:
        run: Fresh pass.
        url: Server address.

    Returns:
        Nothing.
    """
    run.page.goto(url)
    run.page.wait_for_selector("body[data-ready]")
    run.page.set_input_files("#file-input", files=[photo_file()])
    # The workspace appears with the first analysis.
    run.page.wait_for_selector("#workspace:not([hidden])")
    run.settle(0)


def walk_without_subject(run, url: str) -> None:
    """Without the model the page says and shows nothing about it.

    Args:
        run: Fresh pass.
        url: Server without the feature.

    Returns:
        Nothing.
    """
    open_photo(run, url)
    page = run.page
    assert not page.is_visible("#subject-box")
    # Automatic, keep, remove: the list is as before.
    assert page.locator("#background option").count() == 3
    assert "ohne KI" in page.locator(".retention").first.text_content()
    run.check("subject-off")


def wait_button(run, button: str) -> None:
    """Wait until a button of the box is the visible one.

    Args:
        run: Current pass.
        button: Element id.

    Returns:
        Nothing.
    """
    run.page.wait_for_function(SHOWN, arg=button, timeout=60_000)


def cancel_first_run(run) -> list:
    """Start by keyboard, use the page meanwhile, cancel.

    Args:
        run: Pass with an open photo.

    Returns:
        Layout before the start.
    """
    page = run.page
    assert page.is_visible("#subject-start")
    assert "KI nur zum Freistellen" in page.locator(".retention").first.text_content()
    # The offer, before anything runs.
    run.check("subject-1-offer")
    run.tab_to("#subject-start")
    before = page.evaluate(LAYOUT)
    # Only the keyboard, as some users must.
    run.press("Enter")
    wait_button(run, "subject-cancel")
    assert page.evaluate("document.activeElement.id") == "subject-cancel"
    # The seconds appear with the first status answer.
    page.wait_for_function(
        "() => document.getElementById('subject-progress').textContent.endsWith(' s')"
    )
    # The announcer is filled one frame later, which a busy machine delays.
    page.wait_for_function(
        "() => document.getElementById('announcer').textContent"
        ".includes('Motiv wird freigestellt')"
    )
    assert page.evaluate(LAYOUT) == before, ("running", before, page.evaluate(LAYOUT))
    # Screenshot with the progress text.
    run.check("subject-2-running")
    run.check_main("cutting out")
    # The rest of the page stays usable during the run.
    answers = run.surfaces_done()
    page.click("#margin-more")
    run.settle(answers)
    run.tab_to("#subject-cancel")
    # The same key cancels.
    run.press("Enter")
    wait_button(run, "subject-start")
    assert page.inner_text("#subject-note") == "Freistellen abgebrochen."
    # The focus stays at the place of the button.
    assert page.evaluate("document.activeElement.id") == "subject-start"
    assert page.evaluate(LAYOUT) == before, ("cancelled", page.evaluate(LAYOUT))
    return before


def apply_and_take_back(run, before: list) -> None:
    """Cut out, undo, cut out again at once, go back to the original.

    Args:
        run: Pass with a cancelled run.
        before: Layout before the first start.

    Returns:
        Nothing.
    """
    page = run.page
    colours = page.locator("#colour-list").inner_text()
    run.press("Enter")
    # This run is left to finish.
    wait_button(run, "subject-back")
    run.settle()
    page.wait_for_function(
        "old => document.getElementById('colour-list').innerText !== old", arg=colours
    )
    # The model of the new palette.
    run.settle()
    assert run.surfaces[-1]["background"] == "subject", run.surfaces[-1]
    assert page.input_value("#background") == "subject"
    # Keyboard users continue at the way back.
    assert page.evaluate("document.activeElement.id") == "subject-back"
    assert page.evaluate(LAYOUT)[0] == before[0], ("done", page.evaluate(LAYOUT))
    run.check("subject-3-done")
    # Ctrl+Z restores the original background and its colours.
    answers = run.surfaces_done()
    run.press("Control+z")
    run.settle(answers)
    assert page.input_value("#background") == "auto"
    # The button offers the cut-out again.
    assert page.is_visible("#subject-start")
    assert page.locator("#colour-list").inner_text() == colours
    # The stored cut-out is used again without another run.
    run.tab_to("#subject-start")
    run.press("Enter")
    wait_button(run, "subject-back")
    run.settle()
    # Back without Ctrl+Z.
    run.tab_to("#subject-back")
    answers = run.surfaces_done()
    run.press("Enter")
    # The offer returns.
    wait_button(run, "subject-start")
    run.settle(answers)
    page.wait_for_function(
        "old => document.getElementById('colour-list').innerText === old", arg=colours
    )
    # The former choice is restored.
    assert page.input_value("#background") == "auto"


def feature_walk(feature: str, work: Path):
    """Pick the journey that fits the server.

    Args:
        feature: "on" when the server can cut out subjects.
        work: Scratch folder of the check, as given to server_environment.

    Returns:
        Function of (run, url).
    """
    if feature == "off":
        return walk_without_subject

    def walk(run, url: str) -> None:
        """Walk with the fault switch of this check.

        Args:
            run: Fresh pass.
            url: Server address.

        Returns:
            Nothing.
        """
        walk_subject(run, url, work / "fault")

    return walk


def walk_subject(run, url: str, fault_file: Path) -> None:
    """The whole journey of the cut-out, then both languages and no subject.

    Args:
        run: Fresh pass.
        url: Server with the feature.
        fault_file: Switch of the fake model.

    Returns:
        Nothing.
    """
    fault_file.unlink(missing_ok=True)
    open_photo(run, url)
    page = run.page
    # Cancel first, so both ways are walked.
    apply_and_take_back(run, cancel_first_run(run))
    page.click("#language")
    assert page.inner_text("#subject-start") == "Cut out subject"
    # The hint is translated as well.
    assert "not for landscapes" in page.inner_text("#subject-hint")
    run.check("subject-4-english")
    page.click("#language")
    # A drawing has no photo background: no button.
    page.click("#new-image")
    page.click('[data-example="logo"]')
    page.wait_for_selector("#workspace:not([hidden])")
    assert not page.is_visible("#subject-box")
    # A photo without a clear subject keeps its picture and says why.
    fault_file.write_text("no_subject")
    open_photo(run, url)
    page.click("#subject-start")
    page.wait_for_function(
        "() => document.getElementById('subject-note').textContent.includes('Kein')"
    )
    # Nothing changed, only the note appeared.
    assert page.input_value("#background") == "auto"
    assert page.is_visible("#subject-start")
    run.check("subject-5-nothing")
    # Later runs behave well again.
    fault_file.unlink()

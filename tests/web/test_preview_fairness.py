"""One client cannot keep all preview workers; absurd filter values are cut down."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor  # overlapping requests
from xml.etree import ElementTree  # read the sanitised drawing

import pytest  # parameters
from fastapi.testclient import TestClient  # a second client address

from relief_anything.engine.svg import sanitise_svg

from .conftest import wait_until

# Helpers of the API tests.
from .test_api import error_code, relief_request, running_app, upload

HOG = "10.0.0.1"  # the client that sends expensive drawings
OTHER = "10.0.0.2"  # somebody else
SVG_NS = "{http://www.w3.org/2000/svg}"  # namespace of parsed elements


def draw(client, uploaded: dict, route: str):
    """Ask for a preview picture or a surface.

    Args:
        client: Test client.
        uploaded: Answer of the upload.
        route: "preview" or "surface".

    Returns:
        The response.
    """
    body = {"request": relief_request(uploaded), "variant": "two"}
    return client.post(f"/api/uploads/{uploaded['id']}/{route}", json=body)


def test_one_client_leaves_a_worker_and_places_for_others(
    tmp_path, fault_file, pid_dir
):
    """Hanging drawings of one address delay nobody else."""
    limits = {"parallel_previews": 2, "preview_queue": 2, "preview_timeout_s": 8}
    with running_app(tmp_path / "data", **limits) as first:
        app = first.app
        hog = TestClient(app, client=(HOG, 50000))
        other = TestClient(app, client=(OTHER, 50000))
        # One event loop for all requests, as in the real server.
        hog.portal = other.portal = first.portal
        mine, theirs = upload(hog).json(), upload(other).json()
        # From now on a file in pid_dir means: a worker has read the fault.
        for record in pid_dir.iterdir():
            record.unlink()
        fault_file.write_text("hang")
        with ThreadPoolExecutor(2) as pool:
            tickets = app.state.services.previews.tickets
            # Two hanging calls: with no limit they would hold both workers.
            slow = [
                pool.submit(draw, hog, mine, route)
                for route in ("preview", "surface")
            ]
            wait_until(lambda: len(tickets) == 2 and any(pid_dir.iterdir()))
            fault_file.write_text("")
            # Half of the four places are the most one address gets.
            refused = draw(hog, upload(other).json(), "preview")
            answered = draw(other, theirs, "preview")
            # Served while the hog's first call is still running.
            assert not slow[0].done() or not slow[1].done()
            assert answered.status_code == 200, answered.text
            assert (refused.status_code, error_code(refused)) == (503, "busy")
            # The hanging call ends at its time limit, the waiting one then runs.
            codes = sorted(call.result().status_code for call in slow)
        assert codes == [200, 422]


def sanitised_filter(attributes: str, primitive: str):
    """Sanitise a drawing with one filter.

    Args:
        attributes: Attributes of the filter element.
        primitive: Its content.

    Returns:
        The filter element afterwards.
    """
    content = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<filter id="f" {attributes}>{primitive}</filter>'
        '<rect width="100" height="100" filter="url(#f)"/></svg>'
    )
    # Parses the sanitiser's own output, never an upload.
    drawing = ElementTree.fromstring(sanitise_svg(content.encode()))  # noqa: S314
    return drawing.find(f"{SVG_NS}filter")


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ('x="-1000" y="-99999%" width="1e6" height="500000%"', (-5, -5, 11, 11)),
        # What editors write for wide glows stays as it is.
        ('x="-1.2" y="-450%" width="3.4" height="1000%"', None),
    ],
    ids=["absurd", "usual"],
)
def test_only_absurd_filter_regions_are_cut(given, kept):
    """Regions relative to the object are bounded to a generous size."""
    element = sanitised_filter(given, "<feOffset/>")
    names = ("x", "y", "width", "height")
    # Either untouched text or the bounds as numbers.
    if kept is None:
        written = [element.get(name) for name in names]
        assert written == ["-1.2", "-450%", "3.4", "1000%"]
    else:
        assert [float(element.get(name)) for name in names] == list(kept)


def test_regions_in_user_units_are_left_alone():
    """Their numbers are coordinates; the renderer clips them to the canvas."""
    element = sanitised_filter(
        'filterUnits="userSpaceOnUse" x="0" y="0" width="500" height="500"',
        "<feOffset/>",
    )
    assert element.get("width") == "500"


@pytest.mark.parametrize(
    ("octaves", "kept"), [("100000000", "8"), ("1e8", "8"), ("4", "4"), ("x", "x")]
)
def test_turbulence_octaves_are_bounded(octaves, kept):
    """Octaves beyond eight change no pixel but cost time without end."""
    element = sanitised_filter("", f'<feTurbulence numOctaves="{octaves}"/>')
    assert element[0].get("numOctaves") == kept

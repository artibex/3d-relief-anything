"""Uploaded files: names, types, SVG references and size limits."""
from __future__ import annotations

import pytest  # parameters
from PIL import Image  # oversized picture

# Application with the fakes.
from .conftest import image_bytes, running_app
from .test_api import error_code, upload


@pytest.mark.parametrize(
    "name", ["../../../etc/passwd", "..\\..\\evil.png", "a\x00b/.png", "<svg>.png"]
)
def test_malicious_file_names_never_reach_the_disk(tmp_path, name):
    """The stored file has a fixed name, the download prefix is harmless."""
    with running_app(tmp_path / "data") as client:
        response = upload(client, name=name)
        assert response.status_code == 201, response.text
        # Nothing but letters, digits and separators.
        assert response.json()["name"].replace("_", "").replace("-", "").isalnum()
        stored = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
        files = [p.name for p in stored if (tmp_path / p).is_file()]
        assert sorted(files) == ["image.png", "upload.json"]


@pytest.mark.parametrize(
    ("content", "code", "status"),
    [
        (b"GIF89a" + bytes(40), "unsupported_type", 415),
        (b"%PDF-1.7 pretend", "unsupported_type", 415),
        (b"<html><svg/></html>", "unsupported_type", 415),
        (b"\x89PNG\r\n\x1a\n broken", "invalid_image", 422),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><g></svg>', "invalid_image", 422),
    ],
)
def test_wrong_types_are_refused(client, content, code, status):
    """The content decides, not the name or the claimed type."""
    response = upload(client, content, "picture.png")
    assert (response.status_code, error_code(response)) == (status, code)


def svg(inner: str, prolog: str = "") -> bytes:
    """Wrap markup into an SVG document."""
    head = (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" width="400" height="400">'
    )
    body = '<rect width="300" height="300" fill="#102080"/>'
    return f"{prolog}{head}{body}{inner}</svg>".encode()


@pytest.mark.parametrize(
    "content",
    [
        svg('<image href="/etc/hostname" width="9" height="9"/>'),
        svg('<image xlink:href="file:///data/uploads/x/image.png"/>'),
        svg('<image href="&#47;etc&#47;passwd"/>'),
        svg('<image href="data:image/svg+xml;base64,PHN2Zy8+"/>'),
        svg("<style>@import 'x.css';</style>"),
        svg('<rect style="fill:url(http://example.org/a#b)" width="1" height="1"/>'),
        svg("", '<!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa">]>'),
    ],
)
def test_svg_that_reaches_outside_is_refused(client, content):
    """File references and entities never reach the renderer."""
    response = upload(client, content, "arms.svg")
    assert error_code(response) == "svg_external_reference"


def test_plain_svg_is_accepted_and_never_served_back(client):
    """SVG with internal references works; the original has no download route."""
    content = svg(
        '<defs><circle id="c" r="50" cx="200" cy="200" fill="#ffcc00"/></defs>'
        '<use href="#c"/>',
        '<?xml version="1.0" encoding="UTF-8"?>\n<!-- drawn by hand -->\n',
    )
    response = upload(client, content, "arms.svg")
    assert response.status_code == 201, response.text
    # Neither a route nor a path trick returns the original.
    base = f"/api/uploads/{response.json()['id']}"
    for path in (base, f"{base}/image.svg", "/static/../image.svg"):
        assert client.get(path).status_code in (404, 405)


def test_size_and_pixel_limits(tmp_path):
    """Both the bytes and the decoded size are bounded."""
    with running_app(tmp_path / "data", max_upload_mb=1, max_pixels=10_000) as client:
        big = upload(client, b"\x89PNG\r\n\x1a\n" + bytes(2 * 1024 * 1024))
        assert (big.status_code, error_code(big)) == (413, "file_too_large")
        # Few bytes, but too many pixels.
        wide = upload(client, image_bytes(Image.new("RGB", (200, 200))))
        assert error_code(wide) == "too_many_pixels"
        assert not list((tmp_path / "data" / "uploads").iterdir())
        huge_json = client.post("/api/jobs", content=b"x" * 100_000)
        # Settings bodies have a much smaller limit than uploads.
        assert error_code(huge_json) == "file_too_large"

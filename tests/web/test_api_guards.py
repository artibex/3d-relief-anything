"""Who may ask for what: origins, ids, values, rate and sub path."""
from __future__ import annotations

import pytest  # parameters

# Application with the fakes.
from .conftest import running_app
from .test_api import error_code, relief_request, upload


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site", "Origin": "http://testserver"},
    ],
)
def test_foreign_pages_cannot_change_anything(client, headers):
    """Changing routes refuse requests that another page started."""
    response = upload(client, headers=headers)
    assert (response.status_code, error_code(response)) == (403, "forbidden_origin")
    cancel = client.post("/api/jobs/" + "A" * 22 + "/cancel", headers=headers)
    # Cancel is a changing route too.
    assert cancel.status_code == 403
    delete = client.delete("/api/uploads/" + "A" * 22, headers=headers)
    assert delete.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://testserver"},
        {"Sec-Fetch-Site": "same-origin", "Origin": "https://proxy.example"},
    ],
)
def test_own_page_may_change(client, headers):
    """The own origin passes, also behind a proxy that renames the host."""
    assert upload(client, headers=headers).status_code == 201


def test_ids_and_fields_are_checked(client):
    """Unknown ids, traversal attempts and wrong values get clear codes."""
    for job_id in ("A" * 22, "..%2F..%2Fetc", "short"):
        assert error_code(client.get(f"/api/jobs/{job_id}")) == "not_found"
    uploaded = upload(client).json()
    # A value outside its range.
    body = {"upload_id": uploaded["id"], "request": relief_request(uploaded)}
    body["request"]["margin_mm"] = 500
    wrong = client.post("/api/jobs", json=body)
    assert wrong.json()["error"] == {
        "code": "invalid_request",
        "field": "request.margin_mm",
    }
    # Unknown printers are refused before queueing.
    body["request"] = relief_request(uploaded, printer_id="no_such_printer")
    assert error_code(client.post("/api/jobs", json=body)) == "unknown_printer"
    # Without a bed the own printer has its default size, so the job is queued.
    body["request"] = relief_request(uploaded, printer_id="custom")
    assert client.post("/api/jobs", json=body).status_code == 202


def test_rate_limit_and_forwarded_addresses(tmp_path):
    """Too many changes get 429; forged addresses do not help."""
    with running_app(tmp_path / "data", rate_per_minute=2) as client:
        codes = [
            client.delete(
                "/api/uploads/" + "A" * 22, headers={"X-Forwarded-For": f"10.0.0.{n}"}
            ).status_code
            for n in range(4)
        ]
        assert codes == [404, 404, 429, 429]


@pytest.mark.parametrize("proxy_strips", [True, False])
def test_works_under_a_sub_path(tmp_path, proxy_strips):
    """With RELIEF_ROOT_PATH both kinds of proxy work."""
    with running_app(tmp_path / "data", root_path="/relief") as client:
        prefix = "" if proxy_strips else "/relief"
        assert client.get(f"{prefix}/api/health").status_code == 200
        # Static files are reachable under the prefix too.
        assert client.get(f"{prefix}/static/index.html").status_code == 200
        redirect = client.get("/relief", follow_redirects=False)
        assert redirect.headers["location"] == "/relief/"

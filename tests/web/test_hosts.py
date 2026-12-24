"""Which host names the server answers: the guard against DNS rebinding."""
from __future__ import annotations

import base64  # style hash
import hashlib  # style hash
from pathlib import Path  # data folder

import pytest  # parameters
from fastapi.testclient import TestClient  # in-process HTTP

from relief_anything.runtime.settings import Settings

# The guard and the application that carries it.
from relief_anything.web import security
from relief_anything.web.app import create_app
from relief_anything.web.middleware import HOST_LINES_PER_MINUTE

from .conftest import FAKES

PROXY = "10.0.0.1"  # address of the trusted proxy in these tests
ROUTES = ("/", "/api/health", "/api/config", "/static/index.html")  # read only


def client_of(data_dir: Path, peer: str = "127.0.0.1", **settings) -> TestClient:
    """Build a client that connects from a chosen address.

    Args:
        data_dir: Data folder.
        peer: Address of the direct connection.
        settings: Settings fields.

    Returns:
        Test client; the lifespan is not needed for these routes.
    """
    app = create_app(Settings(data_dir=data_dir, **settings), FAKES)
    return TestClient(app, client=(peer, 50000))


def answer(client: TestClient, host: str, **headers):
    """Read the configuration under a host name.

    Args:
        client: Test client.
        host: Host header.
        headers: Further headers, "_" stands for "-".

    Returns:
        The response.
    """
    extra = {name.replace("_", "-"): value for name, value in headers.items()}
    return client.get("/api/config", headers={"host": host, **extra})


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "127.0.0.1:8000",
        "192.168.178.42:8000",
        "[::1]:8000",
        "[fe80::1]",
        "localhost:8000",
        "LocalHost.",
        "relief.localhost",
        "nas",
        "nas:8000",
        "nas.local:8000",
    ],
)
def test_local_names_need_no_setting(tmp_path, host):
    """Addresses and names no public DNS can point elsewhere always work."""
    assert answer(client_of(tmp_path), host).status_code == 200


@pytest.mark.parametrize("path", ROUTES)
def test_foreign_names_get_nothing(tmp_path, path):
    """A rebound name reads nothing, not even the page."""
    response = client_of(tmp_path).get(path, headers={"host": "evil.example:8000"})
    assert response.status_code == 421
    # The answer itself names the way out for the operator.
    assert response.json()["error"] == {
        "code": "unknown_host",
        "field": "RELIEF_ALLOWED_HOSTS",
    }
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("method", ["POST", "DELETE", "OPTIONS", "HEAD"])
def test_foreign_names_are_refused_for_every_method(tmp_path, method):
    """Host and Origin of the attacker match each other, so the origin is no help."""
    headers = {"host": "evil.example:8000", "origin": "http://evil.example:8000"}
    response = client_of(tmp_path).request(method, "/api/jobs", headers=headers)
    assert response.status_code == 421


@pytest.mark.parametrize(
    "host",
    ["evil.example", "nas.local.evil.example", "127.0.0.1.evil.example", "a.b:1:2"],
)
def test_lookalikes_are_refused(tmp_path, host):
    """A local looking start does not make a name local."""
    assert answer(client_of(tmp_path), host).status_code == 421


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("relief.example.org", 200),
        ("Relief.Example.ORG.:443", 200),
        ("a.home.example", 200),
        ("home.example", 421),
        ("relief.example.org.evil.example", 421),
        ("evilhome.example", 421),
    ],
)
def test_listed_names_and_patterns(tmp_path, host, status):
    """RELIEF_ALLOWED_HOSTS takes exact names and "*." for all subdomains."""
    allowed = ("relief.example.org", "*.home.example")
    client = client_of(tmp_path, allowed_hosts=allowed)
    assert answer(client, host).status_code == status


def test_hosts_of_allowed_origins_count(tmp_path):
    """An operator who listed the public origin has nothing more to do."""
    origins = ("https://relief.example.org:8443",)
    client = client_of(tmp_path, allowed_origins=origins)
    assert answer(client, "relief.example.org:8443").status_code == 200


@pytest.mark.parametrize(
    ("host", "forwarded", "status"),
    [
        ("127.0.0.1:8000", "relief.example.org", 200),
        ("relief-anything:8000", "relief.example.org", 200),
        ("127.0.0.1:8000", "evil.example", 421),
        # A browser that reaches the proxy's address directly may send this header.
        ("evil.example:8000", "localhost", 421),
        # A proxy that appends keeps what the client claimed on the left.
        ("127.0.0.1:8000", "localhost, evil.example", 421),
    ],
)
def test_trusted_proxy_names_are_judged(tmp_path, host, forwarded, status):
    """Behind a proxy the forwarded name must be known, and the Host one too."""
    client = client_of(
        tmp_path,
        peer=PROXY,
        allowed_hosts=("relief.example.org",),
        trusted_proxies=Settings.from_env(
            {"RELIEF_TRUSTED_PROXIES": PROXY}
        ).trusted_proxies,
    )
    response = answer(client, host, x_forwarded_host=forwarded)
    assert response.status_code == status


def test_untrusted_peers_cannot_forward_a_name(tmp_path):
    """Without a trusted proxy the header is ignored."""
    client = client_of(tmp_path)
    response = answer(client, "nas", x_forwarded_host="evil.example")
    assert response.status_code == 200


def test_an_unparsable_origin_is_foreign(tmp_path):
    """A broken header is refused like any other, not an internal error."""
    headers = {"host": "127.0.0.1", "origin": "http://["}
    response = client_of(tmp_path).post("/api/jobs", json={}, headers=headers)
    # The parser of the standard library raises for this value.
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden_origin"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_failing_check_still_answers_with_the_headers(tmp_path, monkeypatch):
    """No error of the guard itself leaves an unprotected answer."""

    def broken(*_args):
        """Fail like a bug would. Returns: never."""
        raise RuntimeError("bug")

    monkeypatch.setattr(security, "is_cross_site", broken)
    response = client_of(tmp_path).post("/api/jobs", json={})
    # Same shape and headers as a failing route.
    assert response.json() == {"error": {"code": "internal_error"}}
    assert response.headers["x-frame-options"] == "DENY"


def test_refused_names_cannot_flood_the_log(tmp_path, monkeypatch, caplog):
    """Many refused requests give a few lines, and new ones a minute later."""
    clock = [1000.0]  # simulated seconds
    monkeypatch.setattr(security.time, "monotonic", lambda: clock[0])
    client = client_of(tmp_path)
    # All within one instant of the simulated clock.
    for _ in range(50):
        assert answer(client, "evil.example").status_code == 421
    assert len(caplog.records) == HOST_LINES_PER_MINUTE
    # The operator still learns the name of a later attempt.
    clock[0] += 60
    answer(client, "relief.example.org")
    assert "'relief.example.org'" in caplog.records[-1].getMessage()


BROWSER_ACCEPT = "text/html,application/xhtml+xml,*/*;q=0.8"  # an opened address


@pytest.mark.parametrize(
    ("root_path", "path"),
    [("", "/"), ("", "/anything"), ("/relief", "/relief"), ("/relief", "/relief/")],
)
def test_a_browser_gets_a_readable_page(tmp_path, root_path, path):
    """A person reads what happened in two languages, without the name sent."""
    client = client_of(tmp_path, root_path=root_path)
    headers = {"host": "evil.example", "accept": BROWSER_ACCEPT}
    # A redirect of the sub path must not come before the refusal.
    response = client.get(path, headers=headers, follow_redirects=False)
    assert response.status_code == 421
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    # Both languages, the way out, and nothing from the request or a script.
    assert 'lang="de"' in page and 'lang="en"' in page
    assert "RELIEF_ALLOWED_HOSTS" in page and "betreibt" in page
    assert "evil" not in page and "<script" not in page
    # The policy names the one style block of the page, and nothing unsafe.
    style = page.split("<style>")[1].split("</style>")[0]
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    policy = response.headers["content-security-policy"]
    # The directive carries exactly the hash of what the page contains.
    assert f"style-src 'self' 'sha256-{digest}'" in policy
    assert "unsafe" not in policy
    # Every other protection is the same as on any answer.
    for name, value in security.SECURITY_HEADERS.items():
        assert response.headers[name] == value


@pytest.mark.parametrize(
    ("root_path", "path"), [("", "/api/config"), ("/relief", "/relief/api/config")]
)
def test_the_api_keeps_its_json(tmp_path, root_path, path):
    """Also a browser that opens an API address reads the code."""
    client = client_of(tmp_path, root_path=root_path)
    headers = {"host": "evil.example", "accept": BROWSER_ACCEPT}
    # The path decides, whatever the request says it accepts.
    response = client.get(path, headers=headers)
    assert response.json()["error"]["code"] == "unknown_host"


def test_a_foreign_name_is_not_redirected(tmp_path):
    """The redirect of the sub path would echo the name."""
    client = client_of(tmp_path, root_path="/relief")
    response = client.get(
        "/relief", headers={"host": "evil.example"}, follow_redirects=False
    )
    assert response.status_code == 421


def test_allowed_hosts_are_read_from_the_environment():
    """Names are compared in lower case and without a final dot."""
    environ = {"RELIEF_ALLOWED_HOSTS": " Relief.Example.org., *.Home.example "}
    settings = Settings.from_env(environ)
    assert settings.allowed_hosts == ("relief.example.org", "*.home.example")


@pytest.mark.parametrize(
    "value", ["https://relief.example.org", "relief.example.org:443", "*", "a b"]
)
def test_unusable_host_entries_stop_the_start(value):
    """A URL or a port would silently never match."""
    with pytest.raises(ValueError, match="RELIEF_ALLOWED_HOSTS"):
        Settings.from_env({"RELIEF_ALLOWED_HOSTS": value})

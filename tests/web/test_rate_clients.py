"""Who shares a rate limit budget, also behind proxies and with IPv6."""
from __future__ import annotations

import ipaddress  # trusted proxy network

import pytest  # parameters
from starlette.datastructures import Headers  # repeated header lines

# The decisions under test.
from relief_anything.web import security

PROXY = "10.0.0.1"  # address of the trusted proxy
TRUSTED = (ipaddress.ip_network(PROXY),)  # as parsed from the settings


def forwarded(*lines: str) -> Headers:
    """Build request headers with X-Forwarded-For lines.

    Args:
        lines: Header values in order of arrival.

    Returns:
        The headers.
    """
    raw = [(b"x-forwarded-for", line.encode()) for line in lines]
    return Headers(raw=raw)


def test_a_second_forwarded_line_cannot_be_hidden():
    """The client sends the first line, the proxy adds the second."""
    headers = forwarded("6.6.6.6", "203.0.113.7")
    assert security.client_address(PROXY, headers, TRUSTED) == "203.0.113.7"


def client_of(address: str) -> str:
    """Name the budget of a direct client. Args: address. Returns: key."""
    return security.client_address(address, Headers(), ())


def test_one_ipv6_network_shares_a_budget():
    """A host picks any address of its /64, so they count as one client."""
    assert client_of("2001:db8:1:2::1") == client_of("2001:db8:1:2:ffff::9")
    # The neighbouring network is somebody else.
    assert client_of("2001:db8:1:2::1") != client_of("2001:db8:1:3::1")


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("192.0.2.1", "192.0.2.1"),
        # A dual stack socket reports IPv4 clients in this form.
        ("::ffff:192.0.2.1", "192.0.2.1"),
        ("fe80::1%eth0", "fe80::/64"),
        ("testclient", "testclient"),
    ],
)
def test_other_addresses_keep_their_meaning(address, key):
    """IPv4 clients stay apart, also when mapped into IPv6."""
    assert client_of(address) == key


def test_a_full_table_does_not_forgive_an_active_client(monkeypatch):
    """Many new addresses push out the least recently seen ones only."""
    monkeypatch.setattr(security, "MAX_CLIENTS", 3)
    limiter = security.RateLimiter(1)
    assert limiter.retry_after("greedy", now=0.0) == 0
    for number in range(10):
        limiter.retry_after(f"other-{number}", now=0.0)
        # Still refused although the table overflowed again and again.
        assert limiter.retry_after("greedy", now=0.0) > 0
    assert len(limiter.buckets) == 3

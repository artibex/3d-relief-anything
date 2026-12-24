"""Decisions about requests: who is the client, is it foreign, is it too fast.

Usage: the functions work on plain values; middleware.py applies them. There is
no login here, that belongs to the reverse proxy.
"""
from __future__ import annotations

import ipaddress  # trusted proxy networks
import math  # whole retry seconds
import re  # parts of the Host header
import threading  # limiter state
import time  # token refill
from collections.abc import Mapping  # request headers
from urllib.parse import urlsplit  # origin host

from starlette.datastructures import Headers  # repeated header lines

from relief_anything.web.host_page import STYLE_SOURCE

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})  # cannot change anything
# Name or "[address]", with an optional port; nothing in it can backtrack.
HOST_HEADER = re.compile(r"(\[[^\[\]]*\]|[^:\[\]]*)(?::\d*)?")
LOCAL_SUFFIXES = (".localhost", ".local")  # no public DNS answers for these
HOSTS_SETTING = "RELIEF_ALLOWED_HOSTS"  # named in the refusal
MAX_CLIENTS = 4096  # limiter memory stays bounded
IPV6_CLIENT_BITS = 64  # smallest network a subscriber usually gets
CONTENT_POLICY = "; ".join(
    (
        "default-src 'none'",
        "script-src 'self'",
        # The second entry is the style block of the page for unknown names.
        f"style-src 'self' {STYLE_SOURCE}",
        "img-src 'self' blob: data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
# Sent with every answer.
SECURITY_HEADERS = {
    "content-security-policy": CONTENT_POLICY,
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
}


def _is_trusted(address: str, trusted: tuple) -> bool:
    """Tell whether an address belongs to a configured proxy.

    Args:
        address: IP text.
        trusted: ip_network objects.

    Returns:
        False for texts that are no address.
    """
    try:
        parsed = ipaddress.ip_address(address.strip())
    except ValueError:
        return False
    # Any matching network is enough.
    return any(parsed in network for network in trusted)


def budget_key(address: str) -> str:
    """Name the budget of a client address.

    Args:
        address: IP text, or any other name of a peer.

    Returns:
        The IPv4 address, the /64 network of an IPv6 address, else the text.
    """
    # A zone id names an interface, not another client.
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return address
    # IPv4 addresses are scarce, so each one is a client of its own.
    if isinstance(parsed, ipaddress.IPv4Address):
        return address
    # A dual stack socket hides IPv4 clients in one single /64.
    if parsed.ipv4_mapped:
        return str(parsed.ipv4_mapped)
    # A host owns its whole /64 and can use any address in it.
    return str(ipaddress.ip_network((parsed, IPV6_CLIENT_BITS), strict=False))


def client_address(peer: str, headers: Headers, trusted: tuple) -> str:
    """Find the client behind trusted proxies.

    Args:
        peer: Address of the direct connection.
        headers: Request headers.
        trusted: Networks of trusted proxies.

    Returns:
        Budget key of the last forwarded address that is not a proxy, else of
        the peer.
    """
    if not _is_trusted(peer, trusted):
        return budget_key(peer)
    # All lines count: a proxy may add its own instead of extending the first.
    forwarded = ",".join(headers.getlist("x-forwarded-for"))
    # Read from the right: entries further left can be forged by the client.
    for address in reversed([part.strip() for part in forwarded.split(",")]):
        if address and not _is_trusted(address, trusted):
            return budget_key(address)
    return budget_key(peer)


def request_host(peer: str, headers: Mapping[str, str], trusted: tuple) -> str:
    """Name the host the browser believes it talks to.

    Args:
        peer: Address of the direct connection.
        headers: Lower-case request headers.
        trusted: Networks of trusted proxies.

    Returns:
        Lower-case host, with port when given.
    """
    host = headers.get("host", "")
    if _is_trusted(peer, trusted):
        host = headers.get("x-forwarded-host", host).split(",")[0].strip()
    # Host names compare without regard to case.
    return host.lower()


def claimed_hosts(peer: str, headers: Headers, trusted: tuple) -> list[str]:
    """Collect every host name a request carries.

    Args:
        peer: Address of the direct connection.
        headers: Request headers.
        trusted: Networks of trusted proxies.

    Returns:
        All Host values and, from a trusted proxy, all forwarded ones.
    """
    hosts = headers.getlist("host")
    if _is_trusted(peer, trusted):
        # A browser can set this header too, so it never replaces the Host check.
        for line in headers.getlist("x-forwarded-host"):
            hosts += [part.strip() for part in line.split(",")]
    return hosts


def is_known_host(host: str, allowed_hosts: tuple[str, ...]) -> bool:
    """Tell whether a page under this name may talk to the server.

    A foreign name that is pointed at this server (DNS rebinding) must fail.

    Args:
        host: Host header value, with or without port.
        allowed_hosts: Lower-case names and "*.domain" patterns of the operator.

    Returns:
        True for addresses, local names and listed names.
    """
    # A header that is not "name[:port]" comes from no browser.
    match = HOST_HEADER.fullmatch(host)
    if not match:
        return False
    # Brackets, case and a final dot do not change the name.
    name = match[1].strip("[]").rstrip(".").lower()
    # Public DNS cannot redirect a name without a dot or an mDNS name.
    if "." not in name or name.endswith(LOCAL_SUFFIXES):
        return True
    # Rebinding needs a name, so an address is safe.
    if _is_address(name):
        return True
    return any(
        name == entry or (entry.startswith("*.") and name.endswith(entry[1:]))
        for entry in allowed_hosts
    )


def _is_address(name: str) -> bool:
    """Tell whether a host is an IP literal. Args: name. Returns: bool."""
    # The parser of the standard library knows both address families.
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def is_cross_site(
    headers: Mapping[str, str], host: str, allowed_origins: tuple[str, ...]
) -> bool:
    """Recognise a changing request that another web page started.

    Args:
        headers: Lower-case request headers.
        host: Own host from request_host.
        allowed_origins: Extra origins the operator allows.

    Returns:
        True when the request must be refused.
    """
    origin = headers.get("origin", "").rstrip("/").lower()
    if origin and origin in allowed_origins:
        return False
    # Sec-Fetch-Site is the strongest hint.
    site = headers.get("sec-fetch-site", "")
    # Browsers set this themselves; pages cannot forge it.
    if site == "same-origin":
        return False
    if site and site != "none":
        return True
    # Without it (old browser, command line) the origin decides, when present.
    if not origin:
        return False
    try:
        return urlsplit(origin).netloc != host
    except ValueError:
        # An origin no parser accepts is not this server's.
        return True


class RateLimiter:
    """Token bucket per client."""

    def __init__(self, per_minute: int) -> None:
        """Start with full buckets.

        Args:
            per_minute: Requests allowed per minute and as burst.

        Returns:
            Nothing.
        """
        self.capacity = per_minute
        self.rate = per_minute / 60
        self.buckets: dict[str, tuple[float, float]] = {}  # tokens, time
        self.lock = threading.Lock()

    def retry_after(self, client: str, now: float | None = None) -> int:
        """Take a token.

        Args:
            client: Client address.
            now: Monotonic time, default the clock.

        Returns:
            0 when allowed, else seconds to wait.
        """
        now = time.monotonic() if now is None else now
        with self.lock:
            tokens, stamp = self.buckets.pop(client, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - stamp) * self.rate)
            # A full table forgets whoever was not seen for the longest time.
            if len(self.buckets) >= MAX_CLIENTS:
                del self.buckets[next(iter(self.buckets))]
            if tokens < 1:
                # An empty bucket keeps refilling from now on.
                self.buckets[client] = (tokens, now)
                return math.ceil((1 - tokens) / self.rate)
            self.buckets[client] = (tokens - 1, now)
        return 0

"""One ASGI layer around the app: sub path, origin check, limits, headers.

Usage: ``app.add_middleware(GuardMiddleware, settings=settings)``.
"""
from __future__ import annotations

import re  # routes with their own budget
from urllib.parse import urlsplit  # hosts of allowed origins

from starlette.datastructures import Headers, MutableHeaders  # header access
from starlette.responses import RedirectResponse  # trailing slash

from relief_anything.runtime.settings import Settings
from relief_anything.units import MEGABYTE
from relief_anything.web import bodies, host_page, security

# Refusals in the shared shape and the server log.
from relief_anything.web.errors import error_response
from relief_anything.web.log import LOG

CLIENT_SCOPE_KEY = "relief.client"  # where the routes find the budget key
LOGGED_HOST_LENGTH = 100  # enough to recognise a host name
HOST_LINES_PER_MINUTE = 6  # refused names in the log, so nobody can flood it
UPLOAD_RETRY_SECONDS = 5  # advice when every upload slot is taken
JSON_BODY_LIMIT = 64 * 1024  # largest settings body
FORM_OVERHEAD = 64 * 1024  # multipart framing around the image
UPLOAD_PATH = "/api/uploads"  # the only route with a large body
READ_FACTOR = 10  # status polls are cheap, so they get more
LIVE_FACTOR = 8  # sliders ask often; the warm workers bound the real load
# Routes a slider calls: analysis, flat preview and 3D surface of one upload.
LIVE_PATH = re.compile(r"/api/uploads/[^/]+/(analysis|preview|surface)")


class GuardMiddleware:
    """Refuses bad requests early and stamps security headers on answers."""

    def __init__(self, app, settings: Settings) -> None:
        """Wrap the application.

        Args:
            app: Inner ASGI application.
            settings: Limits, proxies and sub path.

        Returns:
            Nothing.
        """
        self.app = app
        self.settings = settings
        # An origin the operator allows names a host of this server, too.
        origins = settings.allowed_origins
        origin_hosts = (urlsplit(origin).hostname for origin in origins)
        self.allowed_hosts = (*settings.allowed_hosts, *filter(None, origin_hosts))
        self.changes = security.RateLimiter(settings.rate_per_minute)
        self.slots = bodies.UploadSlots()  # uploads in progress
        # One budget for all refused names, whoever sends them.
        self.host_lines = security.RateLimiter(HOST_LINES_PER_MINUTE)
        # Separate budgets for changes, live previews and status polls.
        self.live = security.RateLimiter(settings.rate_per_minute * LIVE_FACTOR)
        self.reads = security.RateLimiter(settings.rate_per_minute * READ_FACTOR)

    async def __call__(self, scope, receive, send) -> None:
        """Handle one ASGI connection.

        Args:
            scope: Connection data.
            receive: Incoming messages.
            send: Outgoing messages.

        Returns:
            Nothing.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # A second response must not be started after a failure.
        started = False

        async def send_guarded(message) -> None:
            """Add the security headers to the response start.

            Args:
                message: Outgoing ASGI message.

            Returns:
                Nothing.
            """
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                for name, value in security.SECURITY_HEADERS.items():
                    # The same headers protect files, API answers and errors.
                    headers[name] = value
                # Answers of the API are private and change quickly.
                is_api = scope["path"].startswith("/api/")
                headers["cache-control"] = "no-store" if is_api else "no-cache"
            await send(message)

        # A failing check is answered like a failing route, with all headers.
        try:
            # The host comes first: a foreign name gets no redirect and no page.
            refusal = (
                self._unknown_host(scope) or self._route(scope) or self._refusal(scope)
            )
            # Redirects and refusals never reach the application.
            if refusal:
                await refusal(scope, receive, send_guarded)
                return
            await self._serve(scope, receive, send_guarded)
        except Exception:  # no traceback or path may reach the client
            LOG.exception("request failed")
            if started:
                raise
            await error_response("internal_error")(scope, receive, send_guarded)

    async def _serve(self, scope, receive, send) -> None:
        """Run the application with a watched body, uploads only in a free slot.

        Args:
            scope: Connection data.
            receive: Incoming messages.
            send: Outgoing messages.

        Returns:
            Nothing.
        """
        watched = bodies.bounded_receive(receive, self._body_limit(scope))
        client = self._client(scope)
        # The routes share the budget key, for example for preview places.
        scope[CLIENT_SCOPE_KEY] = client
        # Only the upload route takes files, so only it needs a slot.
        if not (scope["method"] == "POST" and scope["path"] == UPLOAD_PATH):
            await self.app(scope, watched, send)
            return
        # Refused before a single byte of the body is read.
        if not self.slots.take(client):
            retry = {"retry-after": str(UPLOAD_RETRY_SECONDS)}
            await error_response("busy", headers=retry)(scope, receive, send)
            return
        # The slot covers the whole request, as long as its temporary file lives.
        try:
            await self.app(scope, watched, send)
        finally:
            self.slots.give_back(client)

    def _client(self, scope) -> str:
        """Name the client of a request. Args: scope. Returns: its address."""
        peer = (scope.get("client") or ("unknown", 0))[0]
        # Behind a trusted proxy each real client has its own budget.
        trusted = self.settings.trusted_proxies
        return security.client_address(peer, Headers(scope=scope), trusted)

    def _unknown_host(self, scope):
        """Refuse a request under a name this server does not know.

        Args:
            scope: Connection data.

        Returns:
            421 answer that names the setting, a page for a browser and JSON
            for the API, or None to continue.
        """
        peer = (scope.get("client") or ("unknown", 0))[0]
        headers = Headers(scope=scope)
        trusted = self.settings.trusted_proxies
        # One unknown name among all the claimed ones is enough to refuse.
        for host in security.claimed_hosts(peer, headers, trusted):
            if not security.is_known_host(host, self.allowed_hosts):
                self._log_refused_host(host)
                # A person gets sentences, a program gets the code.
                if self._is_page_request(scope, headers):
                    return host_page.response()
                return error_response("unknown_host", field=security.HOSTS_SETTING)
        return None

    def _is_page_request(self, scope, headers: Headers) -> bool:
        """Tell whether a person opened an address in a browser.

        Args:
            scope: Connection data with the sub path still in place.
            headers: Request headers.

        Returns:
            True when HTML is wanted outside the API.
        """
        # Programs that call the API keep their JSON, whatever they accept.
        path = scope["path"].removeprefix(self.settings.root_path)
        return "text/html" in headers.get("accept", "") and not path.startswith("/api/")

    def _log_refused_host(self, host: str) -> None:
        """Tell the operator about a refused name, a few times a minute.

        Args:
            host: Name the client sent.

        Returns:
            Nothing.
        """
        # A request costs nothing, so each one must not cost a line of the log.
        if self.host_lines.retry_after("refused hosts"):
            return
        # Cut and quoted: the name is whatever the client sent.
        LOG.warning(
            "refused unknown host %r; see %s",
            host[:LOGGED_HOST_LENGTH],
            security.HOSTS_SETTING,
        )

    def _route(self, scope) -> RedirectResponse | None:
        """Remove the sub path from the request path.

        Args:
            scope: Connection data, changed in place.

        Returns:
            A redirect when the slash after the sub path is missing.
        """
        root = self.settings.root_path
        if not root:
            return None
        # Relative URLs of the page need the slash.
        if scope["path"] == root:
            return RedirectResponse(f"{root}/", status_code=308)
        # A proxy may or may not strip the prefix itself.
        if scope["path"].startswith(f"{root}/"):
            scope["path"] = scope["path"][len(root) :]
            scope["raw_path"] = scope["path"].encode()
        return None

    def _body_limit(self, scope) -> int:
        """Largest accepted body of a route.

        Args:
            scope: Connection data.

        Returns:
            Bytes.
        """
        if scope["path"] == UPLOAD_PATH:
            return self.settings.max_upload_mb * MEGABYTE + FORM_OVERHEAD
        return JSON_BODY_LIMIT

    def _refusal(self, scope):
        """Check rate, origin and announced size before anything is read.

        Args:
            scope: Connection data.

        Returns:
            Error response, or None to continue.
        """
        headers = Headers(scope=scope)
        peer = (scope.get("client") or ("unknown", 0))[0]
        trusted = self.settings.trusted_proxies
        # Budgets count per real client, also behind a proxy.
        client = self._client(scope)
        # Reading is cheap, so only changes count against the small budget.
        changing = scope["method"] not in security.SAFE_METHODS
        limiter = self.changes if changing else self.reads
        if LIVE_PATH.fullmatch(scope["path"]):
            # Sliders send many requests to these routes.
            limiter = self.live
        # The page and its files are exempt, the API is not.
        if scope["path"].startswith("/api/"):
            wait = limiter.retry_after(client)
            if wait:
                retry = {"retry-after": str(wait)}
                # Retry-After tells the page when to ask again.
                return error_response("rate_limited", headers=retry)
        if not changing:
            return None
        host = security.request_host(peer, headers, trusted)
        # Cross-site pages must not start or remove anything.
        if security.is_cross_site(headers, host, self.settings.allowed_origins):
            return error_response("forbidden_origin")
        length = headers.get("content-length", "0")
        if not length.isdigit() or int(length) > self._body_limit(scope):
            # An announced oversize is refused before reading.
            return error_response("file_too_large")
        return None

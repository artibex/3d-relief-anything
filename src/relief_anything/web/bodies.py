"""Bounds on request bodies before anything parses them: size, speed and number.

Usage: the middleware takes a slot of ``UploadSlots`` per upload and hands the
application ``bounded_receive(receive, limit)`` instead of ``receive``.
"""
from __future__ import annotations

import asyncio  # waiting time of one chunk
from collections import Counter  # uploads per client

from relief_anything.web.errors import ApiError  # refusals

# An unfinished upload holds up to RELIEF_MAX_UPLOAD_MB of /tmp (often memory).
MAX_UPLOADS = 8  # at once; so /tmp needs 8 x the upload limit
UPLOADS_PER_CLIENT = 4  # one address cannot take every slot
# A phone on a poor line keeps sending; only silence and trickling are cut off.
IDLE_SECONDS = 30.0  # longest pause between two pieces of a body
GRACE_SECONDS = 30.0  # before the average speed is judged
MIN_BYTES_PER_SECOND = 16 * 1024  # 128 kbit/s: 20 MB then take up to 22 minutes
TOO_SLOW_STATUS = 408  # request timeout


class UploadSlots:
    """Count of uploads in progress; used from the event loop only."""

    def __init__(self) -> None:
        """Start with every slot free.

        Returns:
            Nothing.
        """
        self.taken: Counter[str] = Counter()  # slots by client address

    def take(self, client: str) -> bool:
        """Reserve a slot for one upload.

        Args:
            client: Client address.

        Returns:
            False when the server or this client has too many.
        """
        if self.taken.total() >= MAX_UPLOADS:
            return False
        # Checked second, so a lone client is stopped by its own share first.
        if self.taken[client] >= UPLOADS_PER_CLIENT:
            return False
        self.taken[client] += 1
        return True

    def give_back(self, client: str) -> None:
        """Free the slot of a finished upload.

        Args:
            client: Client address.

        Returns:
            Nothing.
        """
        self.taken[client] -= 1
        # Addresses without uploads are forgotten.
        self.taken += Counter()


class SlowBodyError(ApiError):
    """The body stalled or trickles; the connection is closed with the answer."""

    def __init__(self) -> None:
        """Answer 408 with the code the page knows for "try again".

        Returns:
            Nothing.
        """
        super().__init__("busy")
        self.status_code = TOO_SLOW_STATUS
        # The rest of the body must not keep the connection open.
        self.headers = {"connection": "close"}


def bounded_receive(receive, limit: int):
    """Watch the size and speed of a body, because no header can be trusted.

    Args:
        receive: Original ASGI receiver.
        limit: Largest accepted body in bytes.

    Returns:
        Receiver that raises ApiError beyond the limit and SlowBodyError when the
        client stalls.
    """
    received = 0
    started = None  # loop time of the first read
    complete = False

    async def receive_bounded():
        """Pass one message on while the body stays in bounds.

        Returns:
            The ASGI message.
        """
        nonlocal received, started, complete
        if complete:
            # Only the disconnect can follow, and it may take any time.
            return await receive()
        now = asyncio.get_running_loop().time()
        started = now if started is None else started
        # Every received byte buys time at the minimum speed.
        deadline = started + GRACE_SECONDS + received / MIN_BYTES_PER_SECOND
        patience = max(0.0, min(IDLE_SECONDS, deadline - now))
        # Cancelling the server's receive is safe; nothing is read ahead.
        try:
            message = await asyncio.wait_for(receive(), patience)
        except TimeoutError:
            raise SlowBodyError from None
        # A disconnect carries no body and ends the watch as well.
        received += len(message.get("body", b""))
        complete = not message.get("more_body", False)
        # The HTTP error passes FastAPI's body parser unchanged.
        if received > limit:
            raise ApiError("file_too_large")
        return message

    return receive_bounded

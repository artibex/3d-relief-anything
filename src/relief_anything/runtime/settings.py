"""Settings of the service, read from RELIEF_* environment variables.

Usage: ``settings = Settings.from_env()``. Every field has a safe default; a
wrong value stops the start with a message that names the variable.
"""
from __future__ import annotations

import ipaddress  # trusted proxy networks
import os  # environment variables
import re  # host entries
from collections.abc import Mapping  # type of the environment
from dataclasses import dataclass, fields  # the settings record
from pathlib import Path  # data folder

PREFIX = "RELIEF_"  # common prefix of all variables
# Fields that may be 0 because 0 has a meaning of its own.
ZERO_ALLOWED = {"workers", "queue_length", "preview_queue"}
# Entries of RELIEF_ALLOWED_HOSTS: a name, or "*." and a domain.
HOST_PATTERN = re.compile(r"(\*\.)?[a-z0-9_-]+(\.[a-z0-9_-]+)*")


@dataclass(frozen=True)
class Settings:
    """Limits and paths; the field name in upper case is the variable name."""

    data_dir: Path = Path("data")
    host: str = "127.0.0.1"
    port: int = 8000
    root_path: str = ""  # sub path behind a reverse proxy, e.g. "/relief"
    max_upload_mb: int = 20
    max_pixels: int = 40_000_000
    parallel_builds: int = 1
    queue_length: int = 8  # jobs waiting behind the running ones
    build_timeout_s: int = 900
    build_memory_mb: int = 3072  # all processes of one build together
    variant_memory_mb: int = 1024  # estimate that limits parallel variants
    workers: int = 0  # CPU cores, 0 = all the container may use
    parallel_previews: int = 2
    preview_queue: int = 8
    preview_timeout_s: int = 60
    preview_memory_mb: int = 1536
    # Optional cut-out of photo subjects; an empty model path switches it off.
    photo_ai_model: str = ""
    photo_ai_memory_mb: int = 7500  # free memory one model run needs
    photo_ai_timeout_s: int = 300
    # Housekeeping, rate limit and reverse proxy.
    retention_hours: int = 24
    data_max_mb: int = 2048
    cleanup_interval_s: int = 300
    rate_per_minute: int = 90  # changing requests per client
    trusted_proxies: tuple = ()  # networks whose X-Forwarded-* count
    allowed_origins: tuple[str, ...] = ()  # extra origins for changing requests
    allowed_hosts: tuple[str, ...] = ()  # public names of the server

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """Build settings from environment variables.

        Args:
            environ: Variables to read, default is the process environment.

        Returns:
            Settings with defaults for unset or empty variables.

        Raises:
            ValueError: A value cannot be used.
        """
        environ = os.environ if environ is None else environ
        values = {}
        for item in fields(cls):
            # The variable name mirrors the field name.
            name = PREFIX + item.name.upper()
            raw = environ.get(name, "").strip()
            if raw:
                values[item.name] = _parse(name, item.name, raw, item.default)
        # Unset fields keep their defaults.
        return cls(**values)


def _host_pattern(variable: str, item: str) -> str:
    """Check one entry of the host list.

    Args:
        variable: Full variable name for the message.
        item: "name" or "*.domain".

    Returns:
        The entry in lower case without a final dot.

    Raises:
        ValueError: The entry has a scheme, a port or other characters.
    """
    pattern = item.lower().rstrip(".")
    # A URL or a port would never match and lock the operator out silently.
    if not HOST_PATTERN.fullmatch(pattern):
        problem = "host names without scheme and port"
        raise ValueError(f"{variable}: {problem}, not {item!r}")
    return pattern


def _parse(variable: str, field_name: str, raw: str, default: object) -> object:
    """Convert one environment value to the type of its default.

    Args:
        variable: Full variable name for the message.
        field_name: Name of the settings field.
        raw: Non-empty value.
        default: Default value that defines the type.

    Returns:
        The converted value.

    Raises:
        ValueError: The value is not usable.
    """
    if isinstance(default, int):
        minimum = 0 if field_name in ZERO_ALLOWED else 1
        if not raw.isdigit() or int(raw) < minimum:
            # The message names the variable for the operator.
            raise ValueError(f"{variable} must be a whole number >= {minimum}")
        return int(raw)
    if isinstance(default, Path):
        return Path(raw)
    if isinstance(default, tuple):
        items = tuple(item.strip() for item in raw.split(",") if item.strip())
        # Proxy entries are parsed now so that typos fail at start.
        if field_name == "trusted_proxies":
            return tuple(ipaddress.ip_network(item, strict=False) for item in items)
        # Host entries are checked for the same reason.
        if field_name == "allowed_hosts":
            return tuple(_host_pattern(variable, item) for item in items)
        return tuple(item.rstrip("/").lower() for item in items)
    if field_name == "root_path":
        # Stored as "/prefix" without a trailing slash, "" for none.
        trimmed = raw.strip("/")
        return f"/{trimmed}" if trimmed else ""
    return raw

"""Shared probe result type and target parsing helpers."""

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse


@dataclass(slots=True)
class ProbeOutcome:
    """Normalized result of a single probe execution."""

    success: bool
    latency_ms: float
    status_code: int | None = None
    error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def parse_host_port(target: str, default_port: int) -> tuple[str, int]:
    """Parse host:port, scheme://host:port, or bare host targets."""
    value = target.strip()
    for prefix in ("tcp://", "tls://", "ssl://", "http://", "https://"):
        if value.startswith(prefix):
            parsed = urlparse(value)
            host = parsed.hostname or ""
            port = parsed.port or default_port
            if not host:
                raise ValueError(f"Unable to parse host from target {target!r}")
            return host, port

    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            raise ValueError(f"Invalid IPv6 target {target!r}")
        host = value[1:end]
        rest = value[end + 1 :]
        if rest.startswith(":"):
            return host, int(rest[1:])
        return host, default_port

    if value.count(":") == 1:
        host, port_s = value.rsplit(":", 1)
        if port_s.isdigit():
            return host, int(port_s)
    return value, default_port

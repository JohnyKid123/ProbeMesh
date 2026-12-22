"""TCP connect probe with latency measurement."""

from __future__ import annotations

import asyncio
import contextlib
import time

from probemesh.models import Monitor
from probemesh.probes.base import ProbeOutcome, parse_host_port


async def probe_tcp(monitor: Monitor) -> ProbeOutcome:
    """Open a TCP connection to the monitor target and measure latency."""
    try:
        host, port = parse_host_port(monitor.target, default_port=80)
    except ValueError as exc:
        return ProbeOutcome(success=False, latency_ms=0.0, error=str(exc))

    started = time.perf_counter()
    writer: asyncio.StreamWriter | None = None
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=monitor.timeout_seconds,
        )
        latency_ms = (time.perf_counter() - started) * 1000
        failures: list[str] = []
        if monitor.latency_threshold_ms is not None and latency_ms > monitor.latency_threshold_ms:
            failures.append(
                f"latency {latency_ms:.2f}ms exceeded threshold {monitor.latency_threshold_ms}ms"
            )
        return ProbeOutcome(
            success=not failures,
            latency_ms=latency_ms,
            error="; ".join(failures) if failures else None,
            details={"host": host, "port": port, "latency_ms": latency_ms},
        )
    except TimeoutError:
        latency_ms = (time.perf_counter() - started) * 1000
        return ProbeOutcome(
            success=False,
            latency_ms=latency_ms,
            error=f"TCP timeout after {monitor.timeout_seconds}s",
            details={"host": host, "port": port},
        )
    except OSError as exc:
        latency_ms = (time.perf_counter() - started) * 1000
        return ProbeOutcome(
            success=False,
            latency_ms=latency_ms,
            error=str(exc),
            details={"host": host, "port": port},
        )
    finally:
        if writer is not None:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

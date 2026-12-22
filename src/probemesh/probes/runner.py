"""Dispatch a monitor to the matching protocol probe."""

from __future__ import annotations

import httpx

from probemesh.models import Monitor
from probemesh.probes.base import ProbeOutcome
from probemesh.probes.http import probe_http
from probemesh.probes.tcp import probe_tcp
from probemesh.probes.tls import probe_tls

__all__ = ["ProbeOutcome", "run_probe"]


async def run_probe(monitor: Monitor, client: httpx.AsyncClient) -> ProbeOutcome:
    """Run the probe configured on a monitor."""
    probe_type = monitor.probe_type.lower()
    if probe_type == "http":
        return await probe_http(monitor, client)
    if probe_type == "tcp":
        return await probe_tcp(monitor)
    if probe_type == "tls":
        return await probe_tls(monitor)
    return ProbeOutcome(
        success=False,
        latency_ms=0.0,
        error=f"unsupported probe type {monitor.probe_type!r}",
    )

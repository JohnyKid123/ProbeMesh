"""TLS certificate expiry probe."""

from __future__ import annotations

import asyncio
import contextlib
import ssl
import time
from datetime import UTC, datetime

from cryptography import x509

from probemesh.models import Monitor
from probemesh.probes.base import ProbeOutcome, parse_host_port


def _ssl_context(verify: bool) -> ssl.SSLContext:
    if verify:
        return ssl.create_default_context()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _not_after(der: bytes) -> datetime:
    cert = x509.load_der_x509_certificate(der)
    expiry = getattr(cert, "not_valid_after_utc", None)
    if isinstance(expiry, datetime):
        if expiry.tzinfo is None:
            return expiry.replace(tzinfo=UTC)
        return expiry.astimezone(UTC)
    naive = cert.not_valid_after
    return naive.replace(tzinfo=UTC)


async def probe_tls(monitor: Monitor) -> ProbeOutcome:
    """Connect over TLS and fail when the certificate is inside the warning window."""
    try:
        host, port = parse_host_port(monitor.target, default_port=443)
    except ValueError as exc:
        return ProbeOutcome(success=False, latency_ms=0.0, error=str(exc))

    started = time.perf_counter()
    writer: asyncio.StreamWriter | None = None
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(
                host,
                port,
                ssl=_ssl_context(monitor.tls_verify),
                server_hostname=host,
            ),
            timeout=monitor.timeout_seconds,
        )
        latency_ms = (time.perf_counter() - started) * 1000
        ssl_object = writer.get_extra_info("ssl_object")
        if ssl_object is None:
            return ProbeOutcome(
                success=False,
                latency_ms=latency_ms,
                error="TLS handshake completed without an SSL object",
            )
        der = ssl_object.getpeercert(binary_form=True)
        if not der:
            return ProbeOutcome(
                success=False,
                latency_ms=latency_ms,
                error="peer did not present a certificate",
            )
        expires_at = _not_after(der)
        now = datetime.now(UTC)
        days_remaining = (expires_at - now).total_seconds() / 86400
        details = {
            "host": host,
            "port": port,
            "expires_at": expires_at.isoformat(),
            "days_remaining": days_remaining,
            "warning_days": monitor.tls_expiry_warning_days,
            "latency_ms": latency_ms,
        }
        failures: list[str] = []
        if days_remaining < 0:
            failures.append("certificate has expired")
        elif days_remaining <= monitor.tls_expiry_warning_days:
            failures.append(
                f"certificate expires in {days_remaining:.2f} days "
                f"(warning threshold {monitor.tls_expiry_warning_days})"
            )
        if monitor.latency_threshold_ms is not None and latency_ms > monitor.latency_threshold_ms:
            failures.append(
                f"latency {latency_ms:.2f}ms exceeded threshold {monitor.latency_threshold_ms}ms"
            )
        return ProbeOutcome(
            success=not failures,
            latency_ms=latency_ms,
            error="; ".join(failures) if failures else None,
            details=details,
        )
    except TimeoutError:
        latency_ms = (time.perf_counter() - started) * 1000
        return ProbeOutcome(
            success=False,
            latency_ms=latency_ms,
            error=f"TLS timeout after {monitor.timeout_seconds}s",
            details={"host": host, "port": port},
        )
    except (OSError, ssl.SSLError) as exc:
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

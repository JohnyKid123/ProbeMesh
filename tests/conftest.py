"""Shared fixtures: local HTTP/TCP/TLS targets, webhook receiver, and API client."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import ssl
import threading
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from probemesh.config import Settings
from probemesh.main import create_app
from probemesh.models import Monitor


class TargetState:
    """Mutable behavior for the local HTTP probe target and webhook sink."""

    def __init__(self) -> None:
        self.status = 200
        self.body = '{"status":"ok","data":{"count":3,"items":[{"id":"a"}]}}'
        self.content_type = "application/json"
        self.delay_seconds = 0.0
        self.webhook_failures_remaining = 0
        self.webhook_status = 200
        self.requests: list[dict[str, Any]] = []
        self.webhooks: list[dict[str, Any]] = []


def _make_handler(state: TargetState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A003
            return

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0"))
            return self.rfile.read(length) if length else b""

        def do_GET(self) -> None:  # noqa: N802
            if state.delay_seconds:
                threading.Event().wait(state.delay_seconds)
            payload = state.body.encode("utf-8")
            self.send_response(state.status)
            self.send_header("Content-Type", state.content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            state.requests.append({"method": "GET", "path": self.path})

        def do_POST(self) -> None:  # noqa: N802
            body = self._read_body()
            record = {
                "method": "POST",
                "path": self.path,
                "headers": {key: value for key, value in self.headers.items()},
                "body": body,
            }
            if self.path.startswith("/hook"):
                state.webhooks.append(record)
                if state.webhook_failures_remaining > 0:
                    state.webhook_failures_remaining -= 1
                    self.send_response(500)
                    self.end_headers()
                    return
                self.send_response(state.webhook_status)
                self.end_headers()
                return
            state.requests.append(record)
            payload = state.body.encode("utf-8")
            self.send_response(state.status)
            self.send_header("Content-Type", state.content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return Handler


@pytest.fixture
def http_target() -> Iterator[tuple[TargetState, str]]:
    state = TargetState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield state, f"http://{host}:{port}"
    finally:
        server.shutdown()
        thread.join(timeout=2)


@pytest.fixture
async def tcp_target() -> AsyncIterator[tuple[str, int]]:
    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0)
    sockets = server.sockets
    assert sockets is not None
    host, port = sockets[0].getsockname()[:2]
    try:
        yield str(host), int(port)
    finally:
        server.close()
        await server.wait_closed()


def write_certificate(directory: Path, *, days_valid: int, common_name: str = "localhost") -> Path:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days_valid))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / f"cert-{days_valid}.pem"
    key_path = directory / f"key-{days_valid}.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    return cert_path


@pytest.fixture
async def tls_target(tmp_path: Path) -> AsyncIterator[tuple[str, int, Path]]:
    cert_path = write_certificate(tmp_path, days_valid=90)
    key_path = tmp_path / "key-90.pem"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0, ssl=context)
    sockets = server.sockets
    assert sockets is not None
    host, port = sockets[0].getsockname()[:2]
    try:
        yield str(host), int(port), cert_path
    finally:
        server.close()
        await server.wait_closed()


@pytest.fixture
async def tls_expiring_target(tmp_path: Path) -> AsyncIterator[tuple[str, int]]:
    cert_path = write_certificate(tmp_path, days_valid=3)
    key_path = tmp_path / "key-3.pem"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0, ssl=context)
    sockets = server.sockets
    assert sockets is not None
    host, port = sockets[0].getsockname()[:2]
    try:
        yield str(host), int(port)
    finally:
        server.close()
        await server.wait_closed()


def make_monitor(**overrides: Any) -> Monitor:
    values: dict[str, Any] = {
        "id": "mon-1",
        "name": "example",
        "service": "api",
        "probe_type": "http",
        "target": "http://127.0.0.1/health",
        "interval_seconds": 60,
        "timeout_seconds": 2.0,
        "failure_threshold": 3,
        "recovery_threshold": 2,
        "cooldown_seconds": 0,
        "flap_window_seconds": 600,
        "flap_threshold": 4,
        "escalate_after_failures": 6,
        "slo_target": 0.999,
        "slo_window_days": 30,
        "enabled": True,
        "http_method": "GET",
        "expected_status": 200,
        "latency_threshold_ms": None,
        "body_regex": None,
        "json_assertions": [],
        "tls_expiry_warning_days": 14,
        "tls_verify": False,
        "consecutive_failures": 0,
        "consecutive_successes": 0,
    }
    values.update(overrides)
    return Monitor(**values)


@pytest.fixture
async def app_client(tmp_path: Path) -> AsyncIterator[tuple[httpx.AsyncClient, Any]]:
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'probemesh.db'}",
        scheduler_enabled=False,
        webhook_max_attempts=3,
        webhook_retry_base_seconds=0.01,
        webhook_timeout_seconds=2.0,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, app

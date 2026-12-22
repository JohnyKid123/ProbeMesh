"""TCP connect and TLS certificate expiry probe tests."""

from probemesh.probes.base import parse_host_port
from probemesh.probes.tcp import probe_tcp
from probemesh.probes.tls import probe_tls
from tests.conftest import make_monitor


def test_parse_host_port_variants() -> None:
    assert parse_host_port("example.com:8443", 443) == ("example.com", 8443)
    assert parse_host_port("tcp://127.0.0.1:9000", 80) == ("127.0.0.1", 9000)
    assert parse_host_port("tls://localhost", 443) == ("localhost", 443)
    assert parse_host_port("[::1]:1234", 80) == ("::1", 1234)


async def test_tcp_probe_success(tcp_target: tuple[str, int]) -> None:
    host, port = tcp_target
    monitor = make_monitor(probe_type="tcp", target=f"{host}:{port}", timeout_seconds=2.0)
    outcome = await probe_tcp(monitor)
    assert outcome.success is True
    assert outcome.latency_ms >= 0
    assert outcome.details["port"] == port


async def test_tcp_probe_connection_refused() -> None:
    monitor = make_monitor(probe_type="tcp", target="127.0.0.1:1", timeout_seconds=0.5)
    outcome = await probe_tcp(monitor)
    assert outcome.success is False
    assert outcome.error is not None


async def test_tcp_probe_latency_threshold(tcp_target: tuple[str, int]) -> None:
    host, port = tcp_target
    monitor = make_monitor(
        probe_type="tcp",
        target=f"{host}:{port}",
        latency_threshold_ms=0.0001,
    )
    outcome = await probe_tcp(monitor)
    assert outcome.success is False
    assert outcome.error is not None
    assert "latency" in outcome.error


async def test_tls_probe_healthy_certificate(tls_target: tuple[str, int, object]) -> None:
    host, port, _cert = tls_target
    monitor = make_monitor(
        probe_type="tls",
        target=f"{host}:{port}",
        tls_verify=False,
        tls_expiry_warning_days=14,
        timeout_seconds=3.0,
    )
    outcome = await probe_tls(monitor)
    assert outcome.success is True
    assert outcome.details["days_remaining"] > 14
    assert outcome.error is None


async def test_tls_probe_expiry_warning(tls_expiring_target: tuple[str, int]) -> None:
    host, port = tls_expiring_target
    monitor = make_monitor(
        probe_type="tls",
        target=f"{host}:{port}",
        tls_verify=False,
        tls_expiry_warning_days=14,
        timeout_seconds=3.0,
    )
    outcome = await probe_tls(monitor)
    assert outcome.success is False
    assert outcome.error is not None
    assert "expires" in outcome.error
    assert outcome.details["days_remaining"] <= 14

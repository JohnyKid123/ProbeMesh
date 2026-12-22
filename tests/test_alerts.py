"""HMAC signing and webhook retry delivery."""

import json

import httpx
import pytest

from probemesh.alerts import (
    backoff_delay,
    canonical_payload,
    deliver_webhook,
    sign_payload,
    verify_signature,
)


def test_hmac_signature_round_trip() -> None:
    body = canonical_payload({"event": "open", "incident": {"id": "1"}})
    header = sign_payload("s3cret", body)
    assert header.startswith("sha256=")
    assert verify_signature("s3cret", body, header) is True
    assert verify_signature("s3cret", body + b"x", header) is False
    assert verify_signature("other", body, header) is False


def test_canonical_payload_is_stable() -> None:
    left = canonical_payload({"b": 2, "a": 1})
    right = canonical_payload({"a": 1, "b": 2})
    assert left == right
    assert json.loads(left) == {"a": 1, "b": 2}


def test_backoff_delay_doubles() -> None:
    assert backoff_delay(1, 0.25) == 0.25
    assert backoff_delay(2, 0.25) == 0.5
    assert backoff_delay(3, 0.25) == 1.0
    with pytest.raises(ValueError):
        backoff_delay(0, 0.25)


async def test_webhook_delivery_success(http_target: tuple[object, str]) -> None:
    state, base = http_target
    payload = {"event": "open", "timestamp": "2026-12-22T00:00:00+00:00"}
    async with httpx.AsyncClient() as client:
        ok, attempts, status, error, signature = await deliver_webhook(
            client=client,
            url=f"{base}/hook",
            secret="topsecret",
            event="open",
            payload=payload,
            max_attempts=3,
            retry_base_seconds=0.01,
            timeout_seconds=2.0,
        )
    assert ok is True
    assert attempts == 1
    assert status == 200
    assert error is None
    assert signature.startswith("sha256=")
    recorded = state.webhooks[0]  # type: ignore[attr-defined]
    headers = {key.lower(): value for key, value in recorded["headers"].items()}
    assert headers["x-probemesh-signature"] == signature
    assert verify_signature("topsecret", recorded["body"], headers["x-probemesh-signature"])


async def test_webhook_retries_then_succeeds(http_target: tuple[object, str]) -> None:
    state, base = http_target
    state.webhook_failures_remaining = 2  # type: ignore[attr-defined]
    async with httpx.AsyncClient() as client:
        ok, attempts, status, error, _signature = await deliver_webhook(
            client=client,
            url=f"{base}/hook",
            secret="topsecret",
            event="escalate",
            payload={"event": "escalate"},
            max_attempts=4,
            retry_base_seconds=0.01,
            timeout_seconds=2.0,
        )
    assert ok is True
    assert attempts == 3
    assert status == 200
    assert error is None
    assert len(state.webhooks) == 3  # type: ignore[attr-defined]


async def test_webhook_exhausts_retries(http_target: tuple[object, str]) -> None:
    state, base = http_target
    state.webhook_failures_remaining = 10  # type: ignore[attr-defined]
    async with httpx.AsyncClient() as client:
        ok, attempts, status, error, _signature = await deliver_webhook(
            client=client,
            url=f"{base}/hook",
            secret="topsecret",
            event="resolve",
            payload={"event": "resolve"},
            max_attempts=3,
            retry_base_seconds=0.01,
            timeout_seconds=2.0,
        )
    assert ok is False
    assert attempts == 3
    assert status == 500
    assert error is not None

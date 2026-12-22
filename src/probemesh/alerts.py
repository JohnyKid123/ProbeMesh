"""HMAC-signed webhook delivery with exponential-backoff retries."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from typing import Any

import httpx

SIGNATURE_HEADER = "X-ProbeMesh-Signature"
EVENT_HEADER = "X-ProbeMesh-Event"
TIMESTAMP_HEADER = "X-ProbeMesh-Timestamp"


def canonical_payload(payload: dict[str, Any]) -> bytes:
    """Serialize a webhook payload to canonical JSON bytes."""
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


def sign_payload(secret: str, body: bytes) -> str:
    """Return an HMAC-SHA256 signature header value."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, body: bytes, header_value: str) -> bool:
    """Constant-time verification of a ProbeMesh signature header."""
    expected = sign_payload(secret, body)
    return hmac.compare_digest(expected, header_value)


def backoff_delay(attempt: int, base_seconds: float) -> float:
    """Return exponential backoff delay for a 1-indexed attempt number."""
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    return float(base_seconds * (2 ** (attempt - 1)))


async def deliver_webhook(
    *,
    client: httpx.AsyncClient,
    url: str,
    secret: str,
    event: str,
    payload: dict[str, Any],
    max_attempts: int,
    retry_base_seconds: float,
    timeout_seconds: float,
) -> tuple[bool, int, int | None, str | None, str]:
    """POST a signed webhook, retrying with exponential backoff.

    Returns `(ok, attempts, response_status, last_error, signature)`.
    """
    body = canonical_payload(payload)
    signature = sign_payload(secret, body) if secret else sign_payload("", body)
    headers = {
        "Content-Type": "application/json",
        SIGNATURE_HEADER: signature,
        EVENT_HEADER: event,
        TIMESTAMP_HEADER: str(payload.get("timestamp", "")),
    }
    last_error: str | None = None
    response_status: int | None = None
    attempts = 0

    for attempt in range(1, max_attempts + 1):
        attempts = attempt
        try:
            response = await client.post(
                url,
                content=body,
                headers=headers,
                timeout=timeout_seconds,
            )
            response_status = response.status_code
            if 200 <= response.status_code < 300:
                return True, attempts, response_status, None, signature
            last_error = f"webhook returned HTTP {response.status_code}"
        except httpx.HTTPError as exc:
            last_error = str(exc)
            response_status = None

        if attempt < max_attempts:
            await asyncio.sleep(backoff_delay(attempt, retry_base_seconds))

    return False, attempts, response_status, last_error, signature

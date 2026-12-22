"""Pydantic v2 request and response schemas."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ProbeType = Literal["http", "tcp", "tls"]
IncidentStatus = Literal["open", "acknowledged", "resolved"]
ChannelEvent = Literal["open", "escalate", "resolve"]
_DEFAULT_CHANNEL_EVENTS: tuple[ChannelEvent, ...] = ("open", "escalate", "resolve")


class JsonAssertion(BaseModel):
    """A JSONPath equality assertion against an HTTP response body."""

    path: str
    equals: Any


class MonitorCreate(BaseModel):
    """Payload for creating a monitor."""

    name: str = Field(min_length=1, max_length=255)
    service: str = Field(default="default", min_length=1, max_length=255)
    probe_type: ProbeType
    target: str = Field(min_length=1, max_length=2048)
    interval_seconds: int = Field(default=60, ge=1, le=86400)
    timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    failure_threshold: int = Field(default=3, ge=1, le=100)
    recovery_threshold: int = Field(default=2, ge=1, le=100)
    cooldown_seconds: int = Field(default=300, ge=0, le=86400)
    flap_window_seconds: int = Field(default=600, ge=1, le=86400)
    flap_threshold: int = Field(default=4, ge=1, le=100)
    escalate_after_failures: int = Field(default=6, ge=1, le=1000)
    slo_target: float = Field(default=0.999, gt=0, lt=1)
    slo_window_days: Literal[7, 30] = 30
    enabled: bool = True
    http_method: str = Field(default="GET", min_length=1, max_length=16)
    expected_status: int | None = Field(default=200, ge=100, le=599)
    latency_threshold_ms: float | None = Field(default=None, gt=0)
    body_regex: str | None = None
    json_assertions: list[JsonAssertion] = Field(default_factory=list)
    tls_expiry_warning_days: int = Field(default=14, ge=0, le=3650)
    tls_verify: bool = True

    @field_validator("http_method")
    @classmethod
    def normalize_method(cls, value: str) -> str:
        return value.upper()


class MonitorUpdate(BaseModel):
    """Partial update for an existing monitor."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    service: str | None = Field(default=None, min_length=1, max_length=255)
    probe_type: ProbeType | None = None
    target: str | None = Field(default=None, min_length=1, max_length=2048)
    interval_seconds: int | None = Field(default=None, ge=1, le=86400)
    timeout_seconds: float | None = Field(default=None, gt=0, le=120)
    failure_threshold: int | None = Field(default=None, ge=1, le=100)
    recovery_threshold: int | None = Field(default=None, ge=1, le=100)
    cooldown_seconds: int | None = Field(default=None, ge=0, le=86400)
    flap_window_seconds: int | None = Field(default=None, ge=1, le=86400)
    flap_threshold: int | None = Field(default=None, ge=1, le=100)
    escalate_after_failures: int | None = Field(default=None, ge=1, le=1000)
    slo_target: float | None = Field(default=None, gt=0, lt=1)
    slo_window_days: Literal[7, 30] | None = None
    enabled: bool | None = None
    http_method: str | None = Field(default=None, min_length=1, max_length=16)
    expected_status: int | None = Field(default=None, ge=100, le=599)
    latency_threshold_ms: float | None = Field(default=None, gt=0)
    body_regex: str | None = None
    json_assertions: list[JsonAssertion] | None = None
    tls_expiry_warning_days: int | None = Field(default=None, ge=0, le=3650)
    tls_verify: bool | None = None

    @field_validator("http_method")
    @classmethod
    def normalize_method(cls, value: str | None) -> str | None:
        return value.upper() if value is not None else None


class MonitorRead(BaseModel):
    """Monitor representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    service: str
    probe_type: str
    target: str
    interval_seconds: int
    timeout_seconds: float
    failure_threshold: int
    recovery_threshold: int
    cooldown_seconds: int
    flap_window_seconds: int
    flap_threshold: int
    escalate_after_failures: int
    slo_target: float
    slo_window_days: int
    enabled: bool
    http_method: str
    expected_status: int | None
    latency_threshold_ms: float | None
    body_regex: str | None
    json_assertions: list[dict[str, Any]]
    tls_expiry_warning_days: int
    tls_verify: bool
    consecutive_failures: int
    consecutive_successes: int
    last_status: str | None
    last_latency_ms: float | None
    last_checked_at: datetime | None
    last_resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProbeResultRead(BaseModel):
    """Probe execution result."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    monitor_id: str
    success: bool
    latency_ms: float
    status_code: int | None
    error: str | None
    details: dict[str, Any]
    checked_at: datetime


class LatencyPercentiles(BaseModel):
    """Latency percentile summary in milliseconds."""

    p50: float | None
    p95: float | None
    p99: float | None
    sample_count: int


class BurnRates(BaseModel):
    """Multi-window error-budget burn rates."""

    fast_1h: float | None
    slow_6h: float | None
    fast_window_seconds: int
    slow_window_seconds: int
    fast_threshold: float
    slow_threshold: float
    alerting: bool


class SloReport(BaseModel):
    """Live SLO, error budget, burn rate, and latency report."""

    monitor_id: str
    service: str
    slo_target: float
    window_days: int
    sample_count: int
    success_count: int
    availability: float | None
    error_rate: float | None
    error_budget: float
    remaining_error_budget: float | None
    remaining_error_budget_ratio: float | None
    burn_rates: BurnRates
    latency: LatencyPercentiles
    slo_met: bool | None


class IncidentRead(BaseModel):
    """Incident representation."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    monitor_id: str
    fingerprint: str
    status: str
    title: str
    summary: str
    failure_count: int
    escalated: bool
    alerts_suppressed: bool
    opened_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    last_failure_at: datetime | None
    last_alerted_at: datetime | None


class ChannelCreate(BaseModel):
    """Payload for creating a webhook alert channel."""

    name: str = Field(min_length=1, max_length=255)
    channel_type: Literal["webhook"] = "webhook"
    url: str = Field(min_length=1, max_length=2048)
    secret: str = Field(default="", max_length=255)
    enabled: bool = True
    events: list[ChannelEvent] = Field(default_factory=lambda: list(_DEFAULT_CHANNEL_EVENTS))


class ChannelRead(BaseModel):
    """Alert channel representation. Secrets are redacted."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    channel_type: str
    url: str
    enabled: bool
    events: list[str]
    created_at: datetime
    secret_configured: bool = False


class DeliveryLogRead(BaseModel):
    """Webhook delivery log entry."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    channel_id: str
    incident_id: str
    event: str
    payload: dict[str, Any]
    signature: str
    status: str
    attempts: int
    last_error: str | None
    response_status: int | None
    created_at: datetime
    updated_at: datetime


class StatusMonitor(BaseModel):
    """Public status-page row for a single monitor."""

    id: str
    name: str
    service: str
    probe_type: str
    status: str
    last_latency_ms: float | None
    last_checked_at: datetime | None
    availability: float | None
    open_incident: bool


class StatusPage(BaseModel):
    """Public status-page summary."""

    overall: Literal["operational", "degraded", "outage"]
    generated_at: datetime
    monitor_count: int
    operational_count: int
    degraded_count: int
    outage_count: int
    open_incidents: int
    monitors: list[StatusMonitor]


class HealthResponse(BaseModel):
    """Liveness payload."""

    status: Literal["ok"]
    service: str
    version: str

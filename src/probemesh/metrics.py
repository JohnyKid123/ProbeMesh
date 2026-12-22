"""In-process Prometheus metrics registry."""

from __future__ import annotations

from collections import defaultdict
from threading import Lock


class MetricsRegistry:
    """Thread-safe counters and gauges rendered as Prometheus text."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._probe_success: dict[str, int] = defaultdict(int)
        self._probe_failure: dict[str, int] = defaultdict(int)
        self._probe_latency_sum: dict[str, float] = defaultdict(float)
        self._probe_latency_count: dict[str, int] = defaultdict(int)
        self._open_incidents = 0
        self._webhook_success = 0
        self._webhook_failure = 0
        self._slo_availability: dict[str, float] = {}

    def record_probe(self, monitor_id: str, success: bool, latency_ms: float) -> None:
        with self._lock:
            if success:
                self._probe_success[monitor_id] += 1
            else:
                self._probe_failure[monitor_id] += 1
            self._probe_latency_sum[monitor_id] += latency_ms
            self._probe_latency_count[monitor_id] += 1

    def set_open_incidents(self, count: int) -> None:
        with self._lock:
            self._open_incidents = count

    def record_webhook(self, success: bool) -> None:
        with self._lock:
            if success:
                self._webhook_success += 1
            else:
                self._webhook_failure += 1

    def set_slo_availability(self, monitor_id: str, availability: float) -> None:
        with self._lock:
            self._slo_availability[monitor_id] = availability

    def render(self) -> str:
        """Render the registry in Prometheus exposition format."""
        with self._lock:
            lines = [
                "# HELP probemesh_probe_success_total Successful probe executions.",
                "# TYPE probemesh_probe_success_total counter",
            ]
            for monitor_id, success_count in sorted(self._probe_success.items()):
                lines.append(
                    f'probemesh_probe_success_total{{monitor_id="{monitor_id}"}} {success_count}'
                )
            lines.extend(
                [
                    "# HELP probemesh_probe_failure_total Failed probe executions.",
                    "# TYPE probemesh_probe_failure_total counter",
                ]
            )
            for monitor_id, failure_count in sorted(self._probe_failure.items()):
                lines.append(
                    f'probemesh_probe_failure_total{{monitor_id="{monitor_id}"}} {failure_count}'
                )
            lines.extend(
                [
                    "# HELP probemesh_probe_latency_ms_sum Sum of probe latency in milliseconds.",
                    "# TYPE probemesh_probe_latency_ms_sum counter",
                ]
            )
            for monitor_id, latency_sum in sorted(self._probe_latency_sum.items()):
                lines.append(
                    f'probemesh_probe_latency_ms_sum{{monitor_id="{monitor_id}"}} {latency_sum:.6f}'
                )
            lines.extend(
                [
                    "# HELP probemesh_probe_latency_ms_count Count of probe latency samples.",
                    "# TYPE probemesh_probe_latency_ms_count counter",
                ]
            )
            for monitor_id, latency_count in sorted(self._probe_latency_count.items()):
                lines.append(
                    f'probemesh_probe_latency_ms_count{{monitor_id="{monitor_id}"}} {latency_count}'
                )
            lines.extend(
                [
                    "# HELP probemesh_incidents_open Currently open or acknowledged incidents.",
                    "# TYPE probemesh_incidents_open gauge",
                    f"probemesh_incidents_open {self._open_incidents}",
                    "# HELP probemesh_webhook_delivery_total Successful webhook deliveries.",
                    "# TYPE probemesh_webhook_delivery_total counter",
                    f"probemesh_webhook_delivery_total {self._webhook_success}",
                    "# HELP probemesh_webhook_delivery_failures_total Failed webhook deliveries.",
                    "# TYPE probemesh_webhook_delivery_failures_total counter",
                    f"probemesh_webhook_delivery_failures_total {self._webhook_failure}",
                    "# HELP probemesh_slo_availability Current SLO window availability ratio.",
                    "# TYPE probemesh_slo_availability gauge",
                ]
            )
            for monitor_id, availability_value in sorted(self._slo_availability.items()):
                lines.append(
                    "probemesh_slo_availability"
                    f'{{monitor_id="{monitor_id}"}} {availability_value:.6f}'
                )
            lines.append("")
            return "\n".join(lines)

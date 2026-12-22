"""Application service coordinating probes, SLO, incidents, and alerts."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from probemesh.alerts import deliver_webhook
from probemesh.clock import ensure_utc, utcnow
from probemesh.config import Settings
from probemesh.incidents import decide_incident, fingerprint_for
from probemesh.metrics import MetricsRegistry
from probemesh.models import AlertChannel, DeliveryLog, Incident, Monitor, ProbeResult
from probemesh.probes.runner import run_probe
from probemesh.schemas import (
    BurnRates,
    ChannelCreate,
    LatencyPercentiles,
    MonitorCreate,
    MonitorUpdate,
    SloReport,
    StatusMonitor,
    StatusPage,
)
from probemesh.slo import (
    availability,
    burn_rate,
    error_budget,
    percentile,
    remaining_budget_ratio,
    rolling_since,
    window_stats,
)


class ProbeMeshService:
    """Transactional operations for the monitoring engine."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        metrics: MetricsRegistry,
        http_client: httpx.AsyncClient,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.metrics = metrics
        self.http_client = http_client

    async def create_monitor(self, payload: MonitorCreate) -> Monitor:
        async with self.session_factory() as session:
            monitor = Monitor(
                name=payload.name,
                service=payload.service,
                probe_type=payload.probe_type,
                target=payload.target,
                interval_seconds=payload.interval_seconds,
                timeout_seconds=payload.timeout_seconds,
                failure_threshold=payload.failure_threshold,
                recovery_threshold=payload.recovery_threshold,
                cooldown_seconds=payload.cooldown_seconds,
                flap_window_seconds=payload.flap_window_seconds,
                flap_threshold=payload.flap_threshold,
                escalate_after_failures=payload.escalate_after_failures,
                slo_target=payload.slo_target,
                slo_window_days=payload.slo_window_days,
                enabled=payload.enabled,
                http_method=payload.http_method,
                expected_status=payload.expected_status,
                latency_threshold_ms=payload.latency_threshold_ms,
                body_regex=payload.body_regex,
                json_assertions=[item.model_dump() for item in payload.json_assertions],
                tls_expiry_warning_days=payload.tls_expiry_warning_days,
                tls_verify=payload.tls_verify,
            )
            session.add(monitor)
            await session.commit()
            await session.refresh(monitor)
            return monitor

    async def list_monitors(self) -> list[Monitor]:
        async with self.session_factory() as session:
            result = await session.execute(select(Monitor).order_by(Monitor.created_at.asc()))
            return list(result.scalars().all())

    async def get_monitor(self, monitor_id: str) -> Monitor | None:
        async with self.session_factory() as session:
            return await session.get(Monitor, monitor_id)

    async def update_monitor(self, monitor_id: str, payload: MonitorUpdate) -> Monitor | None:
        async with self.session_factory() as session:
            monitor = await session.get(Monitor, monitor_id)
            if monitor is None:
                return None
            data = payload.model_dump(exclude_unset=True)
            if "json_assertions" in data and data["json_assertions"] is not None:
                data["json_assertions"] = [
                    item if isinstance(item, dict) else item.model_dump()
                    for item in payload.json_assertions or []
                ]
            for key, value in data.items():
                setattr(monitor, key, value)
            monitor.updated_at = utcnow()
            await session.commit()
            await session.refresh(monitor)
            return monitor

    async def delete_monitor(self, monitor_id: str) -> bool:
        async with self.session_factory() as session:
            monitor = await session.get(Monitor, monitor_id)
            if monitor is None:
                return False
            await session.delete(monitor)
            await session.commit()
            return True

    async def run_monitor(self, monitor_id: str) -> ProbeResult | None:
        async with self.session_factory() as session:
            monitor = await session.get(Monitor, monitor_id)
            if monitor is None:
                return None
            outcome = await run_probe(monitor, self.http_client)
            now = utcnow()
            result = ProbeResult(
                monitor_id=monitor.id,
                success=outcome.success,
                latency_ms=outcome.latency_ms,
                status_code=outcome.status_code,
                error=outcome.error,
                details=outcome.details,
                checked_at=now,
            )
            session.add(result)

            if outcome.success:
                monitor.consecutive_successes += 1
                monitor.consecutive_failures = 0
                monitor.last_status = "up"
            else:
                monitor.consecutive_failures += 1
                monitor.consecutive_successes = 0
                monitor.last_status = "down"
            monitor.last_latency_ms = outcome.latency_ms
            monitor.last_checked_at = now
            monitor.updated_at = now

            await self._apply_incident_transition(session, monitor, result, now)
            await session.commit()
            await session.refresh(result)
            self.metrics.record_probe(monitor.id, outcome.success, outcome.latency_ms)
            await self._refresh_open_incident_gauge()
            report = await self.compute_slo(monitor.id)
            if report and report.availability is not None:
                self.metrics.set_slo_availability(monitor.id, report.availability)
            return result

    async def compute_slo(self, monitor_id: str) -> SloReport | None:
        async with self.session_factory() as session:
            monitor = await session.get(Monitor, monitor_id)
            if monitor is None:
                return None
            now = utcnow()
            window_start = rolling_since(now, days=monitor.slo_window_days)
            results = await self._results_since(session, monitor.id, window_start)
            success_count, sample_count, latencies = window_stats(results, since=window_start)
            avail = availability(success_count, sample_count)
            budget = error_budget(monitor.slo_target)
            remaining_ratio = remaining_budget_ratio(avail, monitor.slo_target)
            remaining_abs = None if remaining_ratio is None else remaining_ratio * budget

            fast_since = rolling_since(now, seconds=self.settings.slo_fast_window_seconds)
            slow_since = rolling_since(now, seconds=self.settings.slo_slow_window_seconds)
            fast_success, fast_samples, _ = window_stats(results, since=fast_since)
            slow_success, slow_samples, _ = window_stats(results, since=slow_since)
            fast_burn = burn_rate(availability(fast_success, fast_samples), monitor.slo_target)
            slow_burn = burn_rate(availability(slow_success, slow_samples), monitor.slo_target)
            alerting = bool(
                fast_burn is not None
                and slow_burn is not None
                and fast_burn >= self.settings.slo_fast_burn_threshold
                and slow_burn >= self.settings.slo_slow_burn_threshold
            )
            return SloReport(
                monitor_id=monitor.id,
                service=monitor.service,
                slo_target=monitor.slo_target,
                window_days=monitor.slo_window_days,
                sample_count=sample_count,
                success_count=success_count,
                availability=avail,
                error_rate=None if avail is None else 1.0 - avail,
                error_budget=budget,
                remaining_error_budget=remaining_abs,
                remaining_error_budget_ratio=remaining_ratio,
                burn_rates=BurnRates(
                    fast_1h=fast_burn,
                    slow_6h=slow_burn,
                    fast_window_seconds=self.settings.slo_fast_window_seconds,
                    slow_window_seconds=self.settings.slo_slow_window_seconds,
                    fast_threshold=self.settings.slo_fast_burn_threshold,
                    slow_threshold=self.settings.slo_slow_burn_threshold,
                    alerting=alerting,
                ),
                latency=LatencyPercentiles(
                    p50=percentile(latencies, 50),
                    p95=percentile(latencies, 95),
                    p99=percentile(latencies, 99),
                    sample_count=len(latencies),
                ),
                slo_met=None if avail is None else avail >= monitor.slo_target,
            )

    async def list_incidents(self, status: str | None = None) -> list[Incident]:
        async with self.session_factory() as session:
            stmt = select(Incident).order_by(Incident.opened_at.desc())
            if status:
                stmt = stmt.where(Incident.status == status)
            result = await session.execute(stmt)
            return list(result.scalars().all())

    async def get_incident(self, incident_id: str) -> Incident | None:
        async with self.session_factory() as session:
            return await session.get(Incident, incident_id)

    async def acknowledge_incident(self, incident_id: str) -> Incident | None:
        async with self.session_factory() as session:
            incident = await session.get(Incident, incident_id)
            if incident is None:
                return None
            if incident.status == "resolved":
                return incident
            if incident.status == "open":
                incident.status = "acknowledged"
                incident.acknowledged_at = utcnow()
                await session.commit()
                await session.refresh(incident)
            return incident

    async def create_channel(self, payload: ChannelCreate) -> AlertChannel:
        async with self.session_factory() as session:
            channel = AlertChannel(
                name=payload.name,
                channel_type=payload.channel_type,
                url=payload.url,
                secret=payload.secret,
                enabled=payload.enabled,
                events=list(payload.events),
            )
            session.add(channel)
            await session.commit()
            await session.refresh(channel)
            return channel

    async def list_channels(self) -> list[AlertChannel]:
        async with self.session_factory() as session:
            result = await session.execute(
                select(AlertChannel).order_by(AlertChannel.created_at.asc())
            )
            return list(result.scalars().all())

    async def list_deliveries(self, incident_id: str | None = None) -> list[DeliveryLog]:
        async with self.session_factory() as session:
            stmt = select(DeliveryLog).order_by(DeliveryLog.created_at.desc())
            if incident_id:
                stmt = stmt.where(DeliveryLog.incident_id == incident_id)
            result = await session.execute(stmt)
            return list(result.scalars().all())

    async def status_page(self) -> StatusPage:
        monitors = await self.list_monitors()
        incidents = await self.list_incidents()
        active = {
            incident.monitor_id
            for incident in incidents
            if incident.status in {"open", "acknowledged"}
        }
        rows: list[StatusMonitor] = []
        operational = degraded = outage = 0
        for monitor in monitors:
            report = await self.compute_slo(monitor.id)
            avail = report.availability if report else None
            has_incident = monitor.id in active
            if monitor.last_status == "down" or has_incident:
                status = "outage"
                outage += 1
            elif report and report.slo_met is False:
                status = "degraded"
                degraded += 1
            elif monitor.last_status == "up" or monitor.last_status is None:
                status = "operational"
                operational += 1
            else:
                status = "degraded"
                degraded += 1
            rows.append(
                StatusMonitor(
                    id=monitor.id,
                    name=monitor.name,
                    service=monitor.service,
                    probe_type=monitor.probe_type,
                    status=status,
                    last_latency_ms=monitor.last_latency_ms,
                    last_checked_at=monitor.last_checked_at,
                    availability=avail,
                    open_incident=has_incident,
                )
            )
        if outage:
            overall: str = "outage"
        elif degraded or active:
            overall = "degraded"
        else:
            overall = "operational"
        return StatusPage(
            overall=overall,  # type: ignore[arg-type]
            generated_at=utcnow(),
            monitor_count=len(monitors),
            operational_count=operational,
            degraded_count=degraded,
            outage_count=outage,
            open_incidents=len(active),
            monitors=rows,
        )

    async def due_monitors(self) -> list[Monitor]:
        now = utcnow()
        monitors = [monitor for monitor in await self.list_monitors() if monitor.enabled]
        due: list[Monitor] = []
        for monitor in monitors:
            if monitor.last_checked_at is None:
                due.append(monitor)
                continue
            elapsed = now - ensure_utc(monitor.last_checked_at)
            if elapsed >= timedelta(seconds=monitor.interval_seconds):
                due.append(monitor)
        return due

    async def _results_since(
        self, session: AsyncSession, monitor_id: str, since: Any
    ) -> list[ProbeResult]:
        result = await session.execute(
            select(ProbeResult)
            .where(ProbeResult.monitor_id == monitor_id, ProbeResult.checked_at >= since)
            .order_by(ProbeResult.checked_at.asc())
        )
        return list(result.scalars().all())

    async def _active_incident(self, session: AsyncSession, monitor_id: str) -> Incident | None:
        result = await session.execute(
            select(Incident).where(
                Incident.monitor_id == monitor_id,
                Incident.status.in_(("open", "acknowledged")),
            )
        )
        return result.scalars().first()

    async def _recent_transitions(
        self, session: AsyncSession, monitor: Monitor, now: Any
    ) -> int:
        since = now - timedelta(seconds=monitor.flap_window_seconds)
        opened = await session.execute(
            select(func.count())
            .select_from(Incident)
            .where(Incident.monitor_id == monitor.id, Incident.opened_at >= since)
        )
        resolved = await session.execute(
            select(func.count())
            .select_from(Incident)
            .where(
                Incident.monitor_id == monitor.id,
                Incident.resolved_at.is_not(None),
                Incident.resolved_at >= since,
            )
        )
        return int(opened.scalar_one()) + int(resolved.scalar_one())

    async def _apply_incident_transition(
        self,
        session: AsyncSession,
        monitor: Monitor,
        result: ProbeResult,
        now: Any,
    ) -> None:
        incident = await self._active_incident(session, monitor.id)
        transitions = await self._recent_transitions(session, monitor, now)
        decision = decide_incident(
            success=result.success,
            consecutive_failures=monitor.consecutive_failures,
            consecutive_successes=monitor.consecutive_successes,
            failure_threshold=monitor.failure_threshold,
            recovery_threshold=monitor.recovery_threshold,
            has_active_incident=incident is not None,
            incident_failure_count=(incident.failure_count + (0 if result.success else 1))
            if incident
            else 0,
            escalate_after_failures=monitor.escalate_after_failures,
            already_escalated=bool(incident.escalated) if incident else False,
            last_resolved_at=monitor.last_resolved_at,
            cooldown_seconds=monitor.cooldown_seconds,
            recent_transitions=transitions,
            flap_threshold=monitor.flap_threshold,
            now=now,
        )

        if decision.action == "open":
            incident = Incident(
                monitor_id=monitor.id,
                fingerprint=fingerprint_for(monitor.id),
                status="open",
                title=f"{monitor.name} is failing",
                summary=result.error or "probe failed",
                failure_count=monitor.consecutive_failures,
                alerts_suppressed=decision.suppress_alert,
                opened_at=now,
                last_failure_at=now,
            )
            session.add(incident)
            await session.flush()
            if not decision.suppress_alert:
                await self._dispatch(session, incident, monitor, "open", now)
            return

        if incident is None:
            return

        if not result.success:
            incident.failure_count += 1
            incident.last_failure_at = now
            incident.summary = result.error or incident.summary

        if decision.action == "escalate":
            incident.escalated = True
            if not decision.suppress_alert:
                await self._dispatch(session, incident, monitor, "escalate", now)
            return

        if decision.action == "resolve":
            incident.status = "resolved"
            incident.resolved_at = now
            monitor.last_resolved_at = now
            if not decision.suppress_alert and not incident.alerts_suppressed:
                await self._dispatch(session, incident, monitor, "resolve", now)

    async def _dispatch(
        self,
        session: AsyncSession,
        incident: Incident,
        monitor: Monitor,
        event: str,
        now: Any,
    ) -> None:
        channels = await session.execute(
            select(AlertChannel).where(AlertChannel.enabled.is_(True))
        )
        payload = {
            "event": event,
            "timestamp": now.isoformat(),
            "incident": {
                "id": incident.id,
                "status": incident.status if event != "resolve" else "resolved",
                "title": incident.title,
                "summary": incident.summary,
                "failure_count": incident.failure_count,
            },
            "monitor": {
                "id": monitor.id,
                "name": monitor.name,
                "service": monitor.service,
                "target": monitor.target,
                "probe_type": monitor.probe_type,
            },
        }
        incident.last_alerted_at = now
        for channel in channels.scalars().all():
            if event not in channel.events:
                continue
            ok, attempts, response_status, last_error, signature = await deliver_webhook(
                client=self.http_client,
                url=channel.url,
                secret=channel.secret,
                event=event,
                payload=payload,
                max_attempts=self.settings.webhook_max_attempts,
                retry_base_seconds=self.settings.webhook_retry_base_seconds,
                timeout_seconds=self.settings.webhook_timeout_seconds,
            )
            log = DeliveryLog(
                channel_id=channel.id,
                incident_id=incident.id,
                event=event,
                payload=payload,
                signature=signature,
                status="delivered" if ok else "failed",
                attempts=attempts,
                last_error=last_error,
                response_status=response_status,
            )
            session.add(log)
            self.metrics.record_webhook(ok)

    async def _refresh_open_incident_gauge(self) -> None:
        incidents = await self.list_incidents()
        open_count = sum(1 for item in incidents if item.status in {"open", "acknowledged"})
        self.metrics.set_open_incidents(open_count)

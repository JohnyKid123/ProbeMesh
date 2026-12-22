"""FastAPI routers for monitors, incidents, channels, status, health, and metrics."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from probemesh import __version__
from probemesh.models import AlertChannel
from probemesh.schemas import (
    ChannelCreate,
    ChannelRead,
    DeliveryLogRead,
    HealthResponse,
    IncidentRead,
    MonitorCreate,
    MonitorRead,
    MonitorUpdate,
    ProbeResultRead,
    SloReport,
    StatusPage,
)
from probemesh.service import ProbeMeshService

router = APIRouter()


def get_service(request: Request) -> ProbeMeshService:
    service = getattr(request.app.state, "service", None)
    if not isinstance(service, ProbeMeshService):
        raise HTTPException(status_code=500, detail="service not initialized")
    return service


def _channel_read(channel: AlertChannel) -> ChannelRead:
    return ChannelRead(
        id=channel.id,
        name=channel.name,
        channel_type=channel.channel_type,
        url=channel.url,
        enabled=channel.enabled,
        events=list(channel.events),
        created_at=channel.created_at,
        secret_configured=bool(channel.secret),
    )


@router.get("/health", response_model=HealthResponse, tags=["observability"])
async def health() -> HealthResponse:
    return HealthResponse(status="ok", service="ProbeMesh", version=__version__)


@router.get("/metrics", tags=["observability"])
async def metrics(request: Request) -> Response:
    registry = request.app.state.metrics
    return Response(content=registry.render(), media_type="text/plain; version=0.0.4")


@router.post(
    "/api/monitors",
    response_model=MonitorRead,
    status_code=status.HTTP_201_CREATED,
    tags=["monitors"],
)
async def create_monitor(payload: MonitorCreate, request: Request) -> MonitorRead:
    monitor = await get_service(request).create_monitor(payload)
    return MonitorRead.model_validate(monitor)


@router.get("/api/monitors", response_model=list[MonitorRead], tags=["monitors"])
async def list_monitors(request: Request) -> list[MonitorRead]:
    monitors = await get_service(request).list_monitors()
    return [MonitorRead.model_validate(item) for item in monitors]


@router.get("/api/monitors/{monitor_id}", response_model=MonitorRead, tags=["monitors"])
async def get_monitor(monitor_id: str, request: Request) -> MonitorRead:
    monitor = await get_service(request).get_monitor(monitor_id)
    if monitor is None:
        raise HTTPException(status_code=404, detail="monitor not found")
    return MonitorRead.model_validate(monitor)


@router.patch("/api/monitors/{monitor_id}", response_model=MonitorRead, tags=["monitors"])
async def update_monitor(monitor_id: str, payload: MonitorUpdate, request: Request) -> MonitorRead:
    monitor = await get_service(request).update_monitor(monitor_id, payload)
    if monitor is None:
        raise HTTPException(status_code=404, detail="monitor not found")
    return MonitorRead.model_validate(monitor)


@router.delete(
    "/api/monitors/{monitor_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["monitors"],
)
async def delete_monitor(monitor_id: str, request: Request) -> Response:
    deleted = await get_service(request).delete_monitor(monitor_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="monitor not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/api/monitors/{monitor_id}/run",
    response_model=ProbeResultRead,
    tags=["monitors"],
)
async def run_monitor(monitor_id: str, request: Request) -> ProbeResultRead:
    result = await get_service(request).run_monitor(monitor_id)
    if result is None:
        raise HTTPException(status_code=404, detail="monitor not found")
    return ProbeResultRead.model_validate(result)


@router.get("/api/monitors/{monitor_id}/slo", response_model=SloReport, tags=["slo"])
async def monitor_slo(monitor_id: str, request: Request) -> SloReport:
    report = await get_service(request).compute_slo(monitor_id)
    if report is None:
        raise HTTPException(status_code=404, detail="monitor not found")
    return report


@router.get("/api/incidents", response_model=list[IncidentRead], tags=["incidents"])
async def list_incidents(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
) -> list[IncidentRead]:
    incidents = await get_service(request).list_incidents(status_filter)
    return [IncidentRead.model_validate(item) for item in incidents]


@router.post("/api/incidents/{incident_id}/ack", response_model=IncidentRead, tags=["incidents"])
async def acknowledge_incident(incident_id: str, request: Request) -> IncidentRead:
    incident = await get_service(request).acknowledge_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    return IncidentRead.model_validate(incident)


@router.post(
    "/api/channels",
    response_model=ChannelRead,
    status_code=status.HTTP_201_CREATED,
    tags=["channels"],
)
async def create_channel(payload: ChannelCreate, request: Request) -> ChannelRead:
    channel = await get_service(request).create_channel(payload)
    return _channel_read(channel)


@router.get("/api/channels", response_model=list[ChannelRead], tags=["channels"])
async def list_channels(request: Request) -> list[ChannelRead]:
    channels = await get_service(request).list_channels()
    return [_channel_read(item) for item in channels]


@router.get("/api/deliveries", response_model=list[DeliveryLogRead], tags=["channels"])
async def list_deliveries(
    request: Request,
    incident_id: str | None = None,
) -> list[DeliveryLogRead]:
    logs = await get_service(request).list_deliveries(incident_id)
    return [DeliveryLogRead.model_validate(item) for item in logs]


@router.get("/api/status", response_model=StatusPage, tags=["status"])
async def status_page(request: Request) -> StatusPage:
    return await get_service(request).status_page()

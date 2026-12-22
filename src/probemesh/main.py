"""FastAPI application factory and process entrypoint."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI

from probemesh.api import router
from probemesh.config import Settings
from probemesh.db import create_engine, create_session_factory, init_db
from probemesh.metrics import MetricsRegistry
from probemesh.scheduler import ProbeScheduler
from probemesh.service import ProbeMeshService


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a ProbeMesh FastAPI application."""
    resolved = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(resolved.database_url)
        await init_db(engine)
        session_factory = create_session_factory(engine)
        metrics = MetricsRegistry()
        http_client = httpx.AsyncClient()
        service = ProbeMeshService(session_factory, resolved, metrics, http_client)
        scheduler = ProbeScheduler(
            service,
            tick_seconds=resolved.scheduler_tick_seconds,
            concurrency=resolved.probe_concurrency,
        )
        app.state.settings = resolved
        app.state.engine = engine
        app.state.metrics = metrics
        app.state.service = service
        app.state.scheduler = scheduler
        if resolved.scheduler_enabled:
            scheduler.start()
        try:
            yield
        finally:
            await scheduler.stop()
            await http_client.aclose()
            await engine.dispose()

    app = FastAPI(
        title=resolved.app_name,
        description=(
            "Async synthetic monitoring, SLO error-budget burn-rate, "
            "and incident alerting engine."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )
    app.include_router(router)
    return app


app = create_app()


def run() -> None:
    """Run the API with uvicorn."""
    uvicorn.run("probemesh.main:app", host="0.0.0.0", port=8000, reload=False)

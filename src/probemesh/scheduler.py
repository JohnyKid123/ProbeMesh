"""Background scheduler that runs due monitors on their configured intervals."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from probemesh.service import ProbeMeshService

logger = logging.getLogger(__name__)


class ProbeScheduler:
    """Polls for due monitors and executes probes with bounded concurrency."""

    def __init__(self, service: ProbeMeshService, tick_seconds: float, concurrency: int) -> None:
        self.service = service
        self.tick_seconds = tick_seconds
        self._semaphore = asyncio.Semaphore(concurrency)
        self._task: asyncio.Task[None] | None = None
        self._stopped = asyncio.Event()

    def start(self) -> None:
        if self._task is None:
            self._stopped.clear()
            self._task = asyncio.create_task(self._loop(), name="probemesh-scheduler")

    async def stop(self) -> None:
        self._stopped.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while not self._stopped.is_set():
            try:
                await self.run_due_once()
            except Exception:
                logger.exception("scheduler tick failed")
            try:
                await asyncio.wait_for(self._stopped.wait(), timeout=self.tick_seconds)
            except TimeoutError:
                continue

    async def run_due_once(self) -> None:
        due = await self.service.due_monitors()
        if not due:
            return
        await asyncio.gather(*(self._run_one(monitor.id) for monitor in due))

    async def _run_one(self, monitor_id: str) -> None:
        async with self._semaphore:
            try:
                await self.service.run_monitor(monitor_id)
            except Exception:
                logger.exception("probe run failed for monitor %s", monitor_id)

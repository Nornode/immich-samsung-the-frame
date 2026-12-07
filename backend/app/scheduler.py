"""Per-TV background interval scheduler built on APScheduler."""

from __future__ import annotations

import logging
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select

from .models import FrameTV, TVQueuedArtwork
from .tv.manager import FrameTVManager

logger = logging.getLogger(__name__)


class RotationScheduler:
    """Dynamically registers, updates, and removes per-TV rotation jobs."""

    def __init__(self, manager: FrameTVManager) -> None:
        self.manager = manager
        self.scheduler = AsyncIOScheduler(timezone="UTC")

    def _job_id(self, tv_id: str) -> str:
        return f"rotate_tv_{tv_id}"

    async def start(self) -> None:
        self.scheduler.start()
        self.scheduler.add_job(
            self._deliver_queued_artworks,
            trigger=IntervalTrigger(seconds=60),
            id="deliver_queued_artworks",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        await self.sync_all_jobs()

    async def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    async def sync_all_jobs(self) -> None:
        """Synchronize APScheduler jobs with all registered TVs in the database."""
        async with self.manager.session_factory() as session:
            res = await session.execute(select(FrameTV))
            tvs = list(res.scalars().all())

        desired_ids = {self._job_id(tv.id) for tv in tvs if tv.enabled and not tv.paused}
        for job in list(self.scheduler.get_jobs()):
            if job.id.startswith("rotate_tv_") and job.id not in desired_ids:
                job.remove()

        for tv in tvs:
            await self.sync_tv_job(tv)

    async def sync_tv_job(self, tv: FrameTV) -> None:
        """Add, update, or remove the scheduled rotation job for a single TV."""
        job_id = self._job_id(tv.id)
        existing = self.scheduler.get_job(job_id)

        if not tv.enabled or tv.paused:
            if existing is not None:
                existing.remove()
            return

        minutes = max(1, int(tv.rotation_interval_minutes or 30))
        trigger = IntervalTrigger(minutes=minutes)
        if existing is not None:
            existing.reschedule(trigger=trigger)
        else:
            self.scheduler.add_job(
                self._run_scheduled_rotation,
                trigger=trigger,
                id=job_id,
                args=[tv.id],
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

    def remove_tv_job(self, tv_id: str) -> None:
        job = self.scheduler.get_job(self._job_id(tv_id))
        if job is not None:
            job.remove()

    def get_next_run_time(self, tv_id: str) -> datetime | None:
        job = self.scheduler.get_job(self._job_id(tv_id))
        return job.next_run_time if job is not None else None

    async def _run_scheduled_rotation(self, tv_id: str) -> None:
        outcome = await self.manager.rotate_tv(tv_id=tv_id, manual=False, force_wake=False)
        logger.info("Scheduled rotation for %s -> %s: %s", tv_id, outcome.status, outcome.message)

    async def _deliver_queued_artworks(self) -> None:
        async with self.manager.session_factory() as session:
            res = await session.execute(select(TVQueuedArtwork.tv_id))
            tv_ids = [row[0] for row in res.all()]
        for tv_id in tv_ids:
            outcome = await self.manager.deliver_queued_if_ready(tv_id)
            if outcome.status not in {"waiting", "no_queue"}:
                logger.info(
                    "Queued delivery for %s -> %s: %s", tv_id, outcome.status, outcome.message
                )

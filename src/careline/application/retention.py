from __future__ import annotations

import logging
from datetime import timedelta

from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.system import Clock

RETENTION_LEASE_NAME = "retention"


class RetentionMaintenanceService:
    """Remove completed outbox records once their caller data passes the retention cutoff."""

    def __init__(
        self,
        repository: SQLAlchemyCoordinationRepository,
        clock: Clock,
        *,
        worker_id: str,
        outbox_cutoff_days: int,
        batch_size: int,
        lease_seconds: float = 60.0,
        logger: logging.Logger,
    ) -> None:
        """Set the repository, lease owner, and batch and age limits for retention.

        Args:
            repository: Storage for queued texts and the retention lease
            clock: Source of the current time
            worker_id: Identifier checked when acquiring the retention lease
            outbox_cutoff_days: Texts finished longer ago than this are deleted
            batch_size: Most texts deleted in one pass
            lease_seconds: How long one claim on the lease lasts
            logger: Where each pass's deletions are reported
        """

        self._repository = repository
        self._clock = clock
        self._worker_id = worker_id
        self._outbox_cutoff_days = outbox_cutoff_days
        self._batch_size = batch_size
        self._lease_seconds = lease_seconds
        self._logger = logger

    async def run_once(self) -> int:
        """Claim the maintenance lease and return the number of SMS rows removed."""

        now = self._clock.now()
        owned = await self._repository.claim_maintenance_lease(
            RETENTION_LEASE_NAME,
            self._worker_id,
            now,
            now + timedelta(seconds=self._lease_seconds),
        )
        if not owned:
            return 0
        removed = await self._repository.purge_finished_outbox(
            now - timedelta(days=self._outbox_cutoff_days), limit=self._batch_size
        )
        if removed:
            self._logger.info(
                "retention pass removed expired rows",
                extra={
                    "task": "retention",
                    "worker_id": self._worker_id,
                    "removed": removed,
                    "outbox_cutoff_days": self._outbox_cutoff_days,
                },
            )
        return removed

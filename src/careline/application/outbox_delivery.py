from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.system import Clock
from careline.schemas.outbox import OutboxMessage
from careline.sms import SmsDeliveryError, SmsProvider


class OutboxDeliveryService:
    """Deliver due SMS records with bounded concurrency, database leases, and retries.

    A text is marked delivered only after the SMS provider accepts it. A
    failed send is tried again after a delay that doubles each time, up to a
    ceiling, and is set aside as dead-lettered once its attempts run out.
    The lease outlasts the SMS provider's timeout, so no other worker claims
    a text while it is being sent.
    """

    def __init__(
        self,
        repository: SQLAlchemyCoordinationRepository,
        sms: SmsProvider,
        clock: Clock,
        *,
        batch_size: int,
        concurrency: int,
        worker_id: str,
        lease_seconds: float,
        retry_delay_seconds: float,
        retry_max_delay_seconds: float,
        logger: logging.Logger,
    ) -> None:
        """Configure the delivery pass with its outbox, SMS client, and retry settings.

        Args:
            repository: Storage for queued texts
            sms: The SMS provider that sends each text
            clock: Source of the current time
            batch_size: Most texts claimed in one pass
            concurrency: Most texts sent at once
            worker_id: Identifier attached to this process's delivery leases
            lease_seconds: Lifetime of a delivery claim; longer than the SMS timeout
            retry_delay_seconds: Base delay before the first retry
            retry_max_delay_seconds: Maximum time allowed between retry attempts
            logger: Where set-aside texts are reported
        """

        self._repository = repository
        self._sms = sms
        self._clock = clock
        self._batch_size = batch_size
        self._concurrency = concurrency
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._retry_delay_seconds = retry_delay_seconds
        self._retry_max_delay_seconds = retry_max_delay_seconds
        self._logger = logger

    async def run_once(self) -> int:
        """Read one due batch, process it, and return the number of messages selected."""

        messages = await self._repository.list_due_outbox_messages(
            self._clock.now(), limit=self._batch_size
        )
        semaphore = asyncio.Semaphore(self._concurrency)

        async def deliver(message: OutboxMessage) -> None:
            """Wait for a delivery slot before attempting to claim and send the message.

            Args:
                message: A due text
            """

            async with semaphore:
                await self._deliver_one(message)

        await asyncio.gather(*(deliver(message) for message in messages))
        return len(messages)

    async def _deliver_one(self, message: OutboxMessage) -> None:
        """Acquire the message lease, call the provider, and save the result for that lease.

        Args:
            message: A due text
        """

        now = self._clock.now()
        claimed = await self._repository.claim_outbox_message(
            message.message_id,
            self._worker_id,
            now,
            now + timedelta(seconds=self._lease_seconds),
        )
        if claimed is None:
            return
        try:
            await self._sms.send(claimed.destination, claimed.body)
        except SmsDeliveryError as error:
            await self._send_failed(claimed, error)
            return
        await self._repository.acknowledge_outbox_message(
            claimed.message_id, self._worker_id, self._clock.now()
        )

    async def _send_failed(self, message: OutboxMessage, error: SmsDeliveryError) -> None:
        """Reschedule the message or move it to dead letter after the final attempt.

        Args:
            message: The claimed text
            error: Why the SMS provider did not take it
        """

        attempt = message.attempts + 1
        now = self._clock.now()
        error_type = type(error).__name__
        if attempt >= message.max_attempts:
            await self._repository.dead_letter_outbox_message(
                message.message_id, self._worker_id, now, error_type
            )
            self._logger.warning(
                "text could not be sent and was set aside",
                extra={"message_id": message.message_id, "error": str(error)},
            )
            return
        delay = min(
            self._retry_max_delay_seconds,
            self._retry_delay_seconds * (2.0 ** (attempt - 1)),
        )
        await self._repository.retry_outbox_message(
            message.message_id, self._worker_id, now, now + timedelta(seconds=delay), error_type
        )

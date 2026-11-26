from __future__ import annotations

import hashlib

from careline.application.episodes import CareEpisodeService
from careline.application.errors import NotFoundError, SafetyGateError
from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.system import Clock
from careline.schemas.outbox import OutboxMessage, OutboxMessageDraft
from careline.schemas.permissions import PermissionPurpose
from careline.schemas.routing import FacilityRecord


class FacilityDetailsSmsService:
    """Queue a facility information SMS and report its delivery state."""

    def __init__(
        self,
        episodes: CareEpisodeService,
        repository: SQLAlchemyCoordinationRepository,
        facilities: tuple[FacilityRecord, ...],
        clock: Clock,
        *,
        max_attempts: int,
    ) -> None:
        """Configure access to the outbox and the directory used to build the message.

        Args:
            episodes: Care episodes, for the caller's permission and choice
            repository: Storage for the caller's facility choice and queued texts
            facilities: The facility registry, for the name and address
            clock: Source of the current time
            max_attempts: How many times a text is tried before it is set aside
        """

        self._episodes = episodes
        self._repository = repository
        self._facilities: dict[str, FacilityRecord] = {}
        for facility in facilities:
            self._facilities[facility.facility_id] = facility
        self._clock = clock
        self._max_attempts = max_attempts

    async def request(
        self, episode_id: str, *, phone_number: str, idempotency_key: str
    ) -> OutboxMessage:
        """Queue the chosen facility's name, address, and any available landmark for this caller.

        The number is kept only on the queued message, never on the episode.

        Args:
            episode_id: The caller's episode
            phone_number: The number the person on this call is reachable on
            idempotency_key: The request key, which also names the message
        """

        episode = await self._episodes.get(episode_id)
        if not episode.permissions.allows(PermissionPurpose.FUTURE_COMMUNICATIONS):
            raise SafetyGateError("facility-details SMS permission has not been granted")
        accepted_id = episode.coordination.accepted_destination_id
        if accepted_id is None:
            raise SafetyGateError("facility-details SMS requires an accepted destination")
        accepted = await self._repository.get_accepted_destination(accepted_id)
        facility = self._facilities[accepted.facility_id]
        address_parts: list[str] = []
        for part in facility.address.split(","):
            if part.strip():
                address_parts.append(part.strip())
        landmark = facility.address
        if len(address_parts) > 1:
            landmark = address_parts[1]
        now = self._clock.now()
        digest = hashlib.sha256(f"{episode_id}\0{idempotency_key}".encode()).hexdigest()[:32]
        return await self._repository.enqueue_outbox_message(
            OutboxMessageDraft(
                message_id=f"facility-sms-{digest}",
                episode_id=episode_id,
                destination=phone_number,
                body=(
                    f"CareLine: {facility.name}. Address: {facility.address}. "
                    f"Nearby landmark or area: {landmark}."
                ),
                available_at=now,
                max_attempts=self._max_attempts,
                created_at=now,
            )
        )

    async def status(self, episode_id: str, message_id: str) -> OutboxMessage:
        """Read one facility SMS after checking that it belongs to the same episode.

        Args:
            episode_id: The caller's episode
            message_id: The message id the agent was given when the text was queued
        """

        message = await self._repository.get_outbox_message(message_id)
        if message is None:
            raise NotFoundError("facility-details SMS was not found")
        if message.episode_id != episode_id:
            raise NotFoundError("facility-details SMS was not found")
        return message

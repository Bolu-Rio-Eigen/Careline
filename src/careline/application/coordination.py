from __future__ import annotations

from pydantic import JsonValue

from careline.application.audit import audit_event
from careline.application.errors import ConflictError
from careline.application.policy import PolicyEnforcer
from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.system import Clock, IdFactory
from careline.schemas.commands import AcceptChosenDestination, RecordFacilityResponse
from careline.schemas.episode import CareEpisode
from careline.schemas.events import EpisodeActor, EpisodeEventDraft, EpisodeEventType
from careline.schemas.policy import CareAction, PolicyContext
from careline.schemas.referral import (
    AcceptedDestination,
    DestinationConfirmation,
    Referral,
    ReferralStatus,
)
from careline.schemas.transfer import TransferPacket


class CoordinationService:
    """Manage destination selection, the facility's answer, and the recorded disclosure."""

    def __init__(
        self,
        repository: SQLAlchemyCoordinationRepository,
        policy: PolicyEnforcer,
        clock: Clock,
        ids: IdFactory,
    ) -> None:
        """Set up coordination with episode storage and the authorization service.

        Args:
            repository: Storage for episodes, chosen facilities and referrals
            policy: Checks the handoff rules
            clock: Source of the current time
            ids: Generator for new ids
        """

        self._repository = repository
        self._policy = policy
        self._clock = clock
        self._ids = ids

    async def accept_destination(
        self, command: AcceptChosenDestination, *, actor: EpisodeActor
    ) -> AcceptedDestination:
        """Save the caller's chosen facility and supersede any earlier active destination.

        Args:
            command: The episode, the facility and the turn the choice came from
            actor: The agent recording the choice

        Raises:
            ConflictError: If the caller's details were already shared with a facility
        """

        episode = await self._repository.get_episode(command.episode_id)
        if episode.coordination.referral_id is not None:
            raise ConflictError("the caller's details were already shared with a facility")
        now = self._clock.now()
        confirmation = DestinationConfirmation(
            confirmation_id=self._ids.new("destination-confirmation"),
            episode_id=command.episode_id,
            facility_id=command.facility_id,
            actor_id=actor.actor_id,
            source_turn_id=command.source_turn_id,
            created_at=now,
        )
        destination = AcceptedDestination(
            accepted_destination_id=self._ids.new("destination"),
            facility_id=command.facility_id,
            accepted_at=now,
        )
        coordination = episode.coordination.model_copy(
            update={
                "accepted_destination_id": destination.accepted_destination_id,
                "referral_id": None,
                "facility_response": None,
            }
        )
        await self._repository.commit_acceptance(
            episode.model_copy(update={"coordination": coordination}),
            destination,
            episode.coordination.accepted_destination_id,
            confirmation,
            (
                self._event(
                    command.episode_id,
                    EpisodeEventType.DESTINATION_CONFIRMATION_RECORDED,
                    actor,
                    {
                        "confirmation_id": confirmation.confirmation_id,
                        "facility_id": command.facility_id,
                    },
                ),
                self._event(
                    command.episode_id,
                    EpisodeEventType.DESTINATION_ACCEPTED,
                    actor,
                    {"destination_id": destination.accepted_destination_id},
                ),
            ),
        )
        return destination

    async def record_facility_response(
        self, command: RecordFacilityResponse, *, actor: EpisodeActor
    ) -> CareEpisode:
        """Save the facility's response against the destination that was actually consulted.

        Args:
            command: The episode, the facility choice the answer is about, and the answer
            actor: The agent that made the call

        Raises:
            ConflictError: If the answer is about a facility the caller has moved on from
        """

        episode = await self._repository.get_episode(command.episode_id)
        coordination = episode.coordination
        if coordination.accepted_destination_id != command.accepted_destination_id:
            raise ConflictError("the facility answer is not for the current accepted destination")
        answered = coordination.model_copy(update={"facility_response": command.response})
        return await self._repository.save_episode(
            episode.model_copy(update={"coordination": answered}),
            self._event(
                command.episode_id,
                EpisodeEventType.FACILITY_RESPONSE_RECORDED,
                actor,
                {
                    "destination_id": command.accepted_destination_id,
                    "response": command.response.value,
                },
            ),
        )

    async def record_handoff(
        self, episode_id: str, shared_details: str, *, actor: EpisodeActor
    ) -> Referral:
        """Record the referral and the exact details disclosed during the private facility call.

        Call only after the facility said it can receive the caller and heard
        their details. The referral keeps exactly what the facility was told.

        Args:
            episode_id: The caller's episode
            shared_details: The notes read to the facility
            actor: The agent that made the call

        Raises:
            SafetyGateError: If the handoff rules are not met
        """

        episode = await self._repository.get_episode(episode_id)
        await self._policy.require(
            CareAction.CREATE_REFERRAL, PolicyContext(episode=episode, actor=actor)
        )
        destination_id = episode.coordination.accepted_destination_id
        assert destination_id is not None
        destination = await self._repository.get_accepted_destination(destination_id)
        now = self._clock.now()
        referral = Referral(
            referral_id=self._ids.new("referral"),
            episode_id=episode_id,
            destination=destination,
            status=ReferralStatus.INFORMATION_SHARED,
            created_at=now,
        )
        packet = TransferPacket(
            packet_id=self._ids.new("transfer"),
            episode_id=episode_id,
            referral_id=referral.referral_id,
            accepted_destination_id=destination_id,
            shared_details=shared_details,
            created_at=now,
        )
        coordination = episode.coordination.model_copy(update={"referral_id": referral.referral_id})
        await self._repository.commit_handoff(
            episode.model_copy(update={"coordination": coordination}),
            referral,
            packet,
            (
                self._event(
                    episode_id,
                    EpisodeEventType.REFERRAL_CREATED,
                    actor,
                    {"referral_id": referral.referral_id},
                ),
                self._event(
                    episode_id,
                    EpisodeEventType.TRANSFER_PACKET_CREATED,
                    actor,
                    {"packet_id": packet.packet_id},
                ),
            ),
        )
        return referral

    def _event(
        self,
        episode_id: str,
        event_type: EpisodeEventType,
        actor: EpisodeActor,
        payload: dict[str, JsonValue],
    ) -> EpisodeEventDraft:
        """Prepare an event that can be committed with the coordination change.

        Args:
            episode_id: The episode the event belongs to
            event_type: What happened
            actor: Who did it
            payload: The event's details
        """

        return audit_event(
            ids=self._ids,
            clock=self._clock,
            episode_id=episode_id,
            event_type=event_type,
            actor=actor,
            payload=payload,
        )

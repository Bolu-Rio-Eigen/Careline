from __future__ import annotations

from careline.application.audit import audit_event
from careline.application.errors import SafetyGateError
from careline.domain.triage import is_urgent
from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.system import Clock, IdFactory
from careline.schemas.commands import (
    ConfirmCallerIdentity,
    CreateCareEpisode,
    GrantPermission,
    RecordCareNeed,
    RecordEpisodeLocation,
    RecordTriage,
)
from careline.schemas.episode import (
    CallerContext,
    CareEpisode,
    CareGoal,
    CoordinationState,
    EpisodeContextSection,
    EpisodeLocation,
    IdentityStatus,
    LocationStatus,
    Triage,
)
from careline.schemas.events import EpisodeActor, EpisodeEventType
from careline.schemas.permissions import PermissionGrant


class CareEpisodeService:
    """Own the episode updates that record what CareLine learned or agreed during a call."""

    def __init__(
        self,
        repository: SQLAlchemyCoordinationRepository,
        clock: Clock,
        ids: IdFactory,
    ) -> None:
        """Set up episode storage and the clock and ID sources used for audit events.

        Args:
            repository: Storage for episodes
            clock: Source of the current time
            ids: Generator for episode and event ids
        """

        self._repository = repository
        self._clock = clock
        self._ids = ids

    async def get(self, episode_id: str) -> CareEpisode:
        """Load the episode with its latest triage decision and recorded permissions.

        Args:
            episode_id: The ID of the episode
        """

        return await self._repository.get_episode(episode_id)

    async def create(self, command: CreateCareEpisode, *, actor: EpisodeActor) -> CareEpisode:
        """Open a care episode for this call and record its opening event.

        Args:
            command: The call's session id and the hashed caller number
            actor: Who started it
        """

        episode = CareEpisode(
            episode_id=self._ids.new("episode"),
            call_session_id=command.call_session_id,
            caller=CallerContext(phone_lookup_key=command.phone_lookup_key),
        )
        return await self._repository.save_episode(
            episode,
            audit_event(
                ids=self._ids,
                clock=self._clock,
                episode_id=episode.episode_id,
                event_type=EpisodeEventType.EPISODE_CREATED,
                actor=actor,
                payload={"call_session_id": command.call_session_id},
            ),
        )

    async def record_triage(self, command: RecordTriage) -> Triage:
        """Apply the newest assessment and save it in the episode's triage history.

        Every assessment is kept with its probabilities, so what CareLine
        judged and when can be reviewed later. Urgency is never lowered.

        Args:
            command: The Decisions model's probabilities for the call so far
        """

        episode = await self._repository.get_episode(command.episode_id)
        triage = Triage(
            urgent=is_urgent(command, episode.triage),
            urgent_probability=command.urgent_probability,
            unclear_probability=command.unclear_probability,
            assessed_at=self._clock.now(),
        )
        await self._repository.add_triage(command.episode_id, triage)
        return triage

    async def record_permission(
        self, command: GrantPermission, *, actor: EpisodeActor
    ) -> CareEpisode:
        """Save the caller's latest answer for one specific permission purpose.

        Args:
            command: The purpose, the decision and the event it came from
            actor: Who recorded it
        """

        episode = await self._repository.get_episode(command.episode_id)
        grant = PermissionGrant(
            purpose=command.purpose,
            decision=command.decision,
            decided_at=self._clock.now(),
            event_id=command.event_id,
        )
        return await self._repository.save_episode(
            episode.model_copy(update={"permissions": episode.permissions.record(grant)}),
            audit_event(
                ids=self._ids,
                clock=self._clock,
                episode_id=command.episode_id,
                event_type=EpisodeEventType.PERMISSION_RECORDED,
                actor=actor,
                payload={"purpose": command.purpose.value, "decision": command.decision.value},
                command_id=command.event_id,
            ),
        )

    async def confirm_caller_identity(
        self, command: ConfirmCallerIdentity, *, actor: EpisodeActor
    ) -> CareEpisode:
        """Record the confirmed link between this episode and a saved caller profile.

        Args:
            command: The episode and the CareLine user id
            actor: Who confirmed it
        """

        episode = await self._repository.get_episode(command.episode_id)
        caller = episode.caller.model_copy(
            update={
                "identity_status": IdentityStatus.CONFIRMED,
                "careline_user_id": command.careline_user_id,
            }
        )
        return await self._repository.save_episode(
            episode.model_copy(update={"caller": caller}),
            audit_event(
                ids=self._ids,
                clock=self._clock,
                episode_id=command.episode_id,
                event_type=EpisodeEventType.IDENTITY_CONFIRMED,
                actor=actor,
                payload={"careline_user_id": command.careline_user_id},
            ),
        )

    async def record_care_need(
        self, command: RecordCareNeed, *, actor: EpisodeActor
    ) -> CareEpisode:
        """Save the care capability and the caller's own description on the episode.

        A call triage has found urgent cannot be recorded as routine antenatal
        care. A change to a different kind of care drops the facility already
        chosen, since it was chosen for the old one.

        Args:
            command: The summary and the kind of care needed
            actor: Who recorded it
        """

        episode = await self._repository.get_episode(command.episode_id)
        if command.capability.is_routine:
            if episode.triage is not None:
                if episode.triage.urgent:
                    raise SafetyGateError(
                        "what the caller said needs urgent care, so it cannot be routine "
                        "antenatal care; record maternity_urgent or paediatric_emergency"
                    )
        coordination = episode.coordination
        if episode.care_goal is not None:
            if episode.care_goal.capability is not command.capability:
                coordination = CoordinationState()
        goal = CareGoal(free_text_summary=command.free_text_summary, capability=command.capability)
        return await self._repository.save_episode(
            episode.model_copy(update={"care_goal": goal, "coordination": coordination}),
            audit_event(
                ids=self._ids,
                clock=self._clock,
                episode_id=command.episode_id,
                event_type=EpisodeEventType.CONTEXT_COMMITTED,
                actor=actor,
                payload={"sections": [EpisodeContextSection.CARE_GOAL.value]},
            ),
        )

    async def record_location(
        self, command: RecordEpisodeLocation, *, actor: EpisodeActor
    ) -> CareEpisode:
        """Save the caller's spoken area and any landmark they provided.

        Args:
            command: The episode and where the caller said they are
            actor: Who recorded it
        """

        episode = await self._repository.get_episode(command.episode_id)
        location = EpisodeLocation(
            status=LocationStatus.CONFIRMED,
            spoken_area=command.spoken_area,
            landmark=command.landmark,
        )
        return await self._repository.save_episode(
            episode.model_copy(update={"location": location}),
            audit_event(
                ids=self._ids,
                clock=self._clock,
                episode_id=command.episode_id,
                event_type=EpisodeEventType.CONTEXT_COMMITTED,
                actor=actor,
                payload={"sections": [EpisodeContextSection.LOCATION.value]},
            ),
        )

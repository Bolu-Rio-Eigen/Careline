from __future__ import annotations

from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.schemas.coordination import CoordinationAction, CoordinationReadiness
from careline.schemas.episode import FacilityResponse, LocationStatus
from careline.schemas.permissions import PermissionPurpose


class CoordinationReadinessService:
    """Use the episode's saved facts and permissions to determine its next coordination action."""

    def __init__(self, repository: SQLAlchemyCoordinationRepository) -> None:
        """Use the episode repository as the source for the readiness check.

        Args:
            repository: Storage for episodes
        """

        self._repository = repository

    async def evaluate(self, episode_id: str) -> CoordinationReadiness:
        """Read the episode and return its next action and any missing prerequisites.

        Every need follows the same steps: the care need, where the caller
        is, the facility they choose, permission to share, and CareLine's
        call to the facility. A routine antenatal need on a call triage found
        urgent must be recorded again as urgent care first.

        Args:
            episode_id: The episode to look at
        """

        episode = await self._repository.get_episode(episode_id)
        goal = episode.care_goal
        if goal is None:
            return CoordinationReadiness(
                action=CoordinationAction.COLLECT_CARE_GOAL,
                missing_prerequisites=("care_need",),
            )
        if goal.capability.is_routine:
            if episode.triage is not None:
                if episode.triage.urgent:
                    return CoordinationReadiness(
                        action=CoordinationAction.COLLECT_CARE_GOAL,
                        missing_prerequisites=("urgent_care_need",),
                    )
        location = episode.location
        if location.status is not LocationStatus.CONFIRMED:
            if not location.spoken_area:
                return CoordinationReadiness(
                    action=CoordinationAction.COLLECT_LOCATION,
                    missing_prerequisites=("confirmed_or_spoken_location",),
                )
        coordination = episode.coordination
        destination_id = coordination.accepted_destination_id
        if destination_id is None:
            return CoordinationReadiness(action=CoordinationAction.CONFIRM_DESTINATION)
        if coordination.referral_id is not None:
            return CoordinationReadiness(action=CoordinationAction.HANDOFF_DELIVERED)
        if PermissionPurpose.HANDOFF_DISCLOSURE not in episode.permissions.grants:
            return CoordinationReadiness(
                action=CoordinationAction.REQUEST_HANDOFF_PERMISSION,
                missing_prerequisites=("handoff_disclosure_permission",),
            )
        response = coordination.facility_response
        if response is None:
            return CoordinationReadiness(action=CoordinationAction.CONSULT_FACILITY)
        if response is FacilityResponse.CAN_RECEIVE:
            return CoordinationReadiness(action=CoordinationAction.COMPLETE_WITHOUT_REFERRAL)
        if response is FacilityResponse.NOT_CONTACTED:
            return CoordinationReadiness(action=CoordinationAction.COMPLETE_WITHOUT_REFERRAL)
        return CoordinationReadiness(
            action=CoordinationAction.CHOOSE_ANOTHER_FACILITY,
            missing_prerequisites=(f"facility_response:{response.value}",),
        )

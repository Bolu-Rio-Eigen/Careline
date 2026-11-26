from __future__ import annotations

from enum import StrEnum

from careline.schemas.base import Schema
from careline.schemas.episode import FacilityResponse


class CoordinationAction(StrEnum):
    """Identify the action the voice agent should take next in the episode.

    CONFIRM_DESTINATION offers the nearest facilities and records the
    caller's choice. COMPLETE_WITHOUT_REFERRAL means the facility can receive
    the caller but their details were not shared, so CareLine offers the
    facility's details by SMS and closes.
    """

    COLLECT_CARE_GOAL = "collect_care_goal"
    COLLECT_LOCATION = "collect_location"
    CONFIRM_DESTINATION = "confirm_destination"
    REQUEST_HANDOFF_PERMISSION = "request_handoff_permission"
    CONSULT_FACILITY = "consult_facility"
    CHOOSE_ANOTHER_FACILITY = "choose_another_facility"
    COMPLETE_WITHOUT_REFERRAL = "complete_without_referral"
    HANDOFF_DELIVERED = "handoff_delivered"


class CoordinationReadiness(Schema):
    """Return the next action together with any prerequisites that are still missing.

    Attributes:
        action: The next step
        missing_prerequisites: What the step is waiting on, if anything
    """

    action: CoordinationAction
    missing_prerequisites: tuple[str, ...] = ()


class FacilityCallResult(Schema):
    """Capture the response and any permitted disclosure from the separate facility call.

    Attributes:
        response: The facility's answer, or why there was none
        summary: Short summary of what the facility said, when it answered
        details_shared: Whether the caller's details were told to the facility
    """

    response: FacilityResponse
    summary: str | None
    details_shared: bool

from __future__ import annotations

from pydantic import Field

from careline.schemas.base import Schema
from careline.schemas.care import CareCapability
from careline.schemas.episode import FacilityResponse
from careline.schemas.permissions import PermissionDecision, PermissionPurpose


class CreateCareEpisode(Schema):
    """Start an episode with the SIP call identifier and the hashed number lookup key."""

    call_session_id: str
    phone_lookup_key: str


class RecordTriage(Schema):
    """Carry the Decisions model's urgency and uncertainty probabilities into episode processing."""

    episode_id: str
    urgent_probability: float = Field(ge=0, le=1)
    unclear_probability: float = Field(ge=0, le=1)


class ConfirmCallerIdentity(Schema):
    """Associate the episode with the caller profile after identity confirmation."""

    episode_id: str
    careline_user_id: str


class GrantPermission(Schema):
    """Record a permission purpose, the caller's decision, and its source turn ID."""

    episode_id: str
    purpose: PermissionPurpose
    decision: PermissionDecision
    event_id: str


class SaveCallerDetails(Schema):
    """Carry the current SIP number and any supplied name into the profile save operation."""

    episode_id: str
    phone_number: str
    name: str | None


class AcceptChosenDestination(Schema):
    """Save the offered destination the caller chose and the source turn that recorded it."""

    episode_id: str
    facility_id: str
    source_turn_id: str


class RecordFacilityResponse(Schema):
    """Associate the facility's consultation response with the selected destination."""

    episode_id: str
    accepted_destination_id: str
    response: FacilityResponse


class RequestCallback(Schema):
    """Request a callback with a key that makes the same command safe to submit again."""

    episode_id: str
    idempotency_key: str


class CancelCallback(Schema):
    """Cancel the identified callback within the caller's episode."""

    episode_id: str
    request_id: str


class RecordCareNeed(Schema):
    """Save both the caller's description of the care needed and its capability code."""

    episode_id: str
    free_text_summary: str
    capability: CareCapability


class RecordEpisodeLocation(Schema):
    """Store the spoken area and any nearby landmark that the caller provided."""

    episode_id: str
    spoken_area: str | None = None
    landmark: str | None = None

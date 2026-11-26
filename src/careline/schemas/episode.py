from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field

from careline.schemas.base import Schema
from careline.schemas.care import CareCapability
from careline.schemas.permissions import LayeredPermissions


class IdentityStatus(StrEnum):
    """Track whether the current caller has confirmed a saved profile.

    CONFIRMED only once they said they are the person saved under this
    number, or agreed to save their details on this call.
    """

    UNRESOLVED = "unresolved"
    CONFIRMED = "confirmed"


class LocationStatus(StrEnum):
    """Track whether the episode has a recorded spoken location."""

    NOT_REQUESTED = "not_requested"
    CONFIRMED = "confirmed"


class EpisodeContextSection(StrEnum):
    """Identify which part of the episode changed in a context update event."""

    CARE_GOAL = "care_goal"
    LOCATION = "location"


class FacilityResponse(StrEnum):
    """Record the availability outcome from the call to the chosen facility.

    Only CAN_RECEIVE lets CareLine share the caller's details. UNAVAILABLE
    means the facility has no number CareLine can call. NOT_CONTACTED means
    facility calling is switched off (local development only), so nobody was
    asked and nothing about the caller is shared.
    """

    CAN_RECEIVE = "can_receive"
    CANNOT_RECEIVE = "cannot_receive"
    UNCERTAIN = "uncertain"
    NO_ANSWER = "no_answer"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    NOT_CONTACTED = "not_contacted"


class CallerContext(Schema):
    """Store the caller identity information currently associated with the episode.

    Attributes:
        phone_lookup_key: The caller's number hashed with HMAC-SHA-256; the
            number itself is never stored on the episode
        identity_status: Whether the caller is linked to a saved profile
        careline_user_id: The saved profile, once linked
    """

    phone_lookup_key: str
    identity_status: IdentityStatus = IdentityStatus.UNRESOLVED
    careline_user_id: str | None = None


class CareGoal(Schema):
    """Keep the caller's description of the problem alongside the requested care capability.

    Attributes:
        free_text_summary: What is happening, in the caller's own words; this is
            what the facility hears, once the caller has agreed to it
        capability: The kind of care, which decides the facilities offered
    """

    free_text_summary: str
    capability: CareCapability


class Triage(Schema):
    """Record the latest urgency decision and its supporting assessment values.

    Attributes:
        urgent: True once any assessment on the episode found the call
            urgent, and never false again after that
        urgent_probability: How likely the person needs care today
        unclear_probability: How likely something the caller said about the
            problem is unclear or contradicts something said earlier
        assessed_at: When the assessment was made
    """

    urgent: bool
    urgent_probability: float = Field(ge=0, le=1)
    unclear_probability: float = Field(ge=0, le=1)
    assessed_at: datetime


class EpisodeLocation(Schema):
    """Keep the caller's spoken area and landmark for facility routing.

    Attributes:
        status: Whether they have said
        spoken_area: The area, in their words
        landmark: A landmark near it, in their words
    """

    status: LocationStatus = LocationStatus.NOT_REQUESTED
    spoken_area: str | None = None
    landmark: str | None = None


class CoordinationState(Schema):
    """Track the selected destination and what has happened so far in coordinating with it.

    Attributes:
        accepted_destination_id: The facility choice CareLine accepted
        referral_id: Set once the caller's details were shared with it
        facility_response: What the accepted facility said on CareLine's
            call; cleared whenever the choice changes
    """

    accepted_destination_id: str | None = None
    referral_id: str | None = None
    facility_response: FacilityResponse | None = None


class CareEpisode(Schema):
    """Collect the caller context, permissions, triage, and coordination state for one care episode.

    Attributes:
        triage: The latest triage, or None before the caller has said anything;
            it is saved on its own after each caller turn, never with the episode
        revision: Bumped on every save, so a stale write is refused
    """

    episode_id: str
    call_session_id: str
    caller: CallerContext
    care_goal: CareGoal | None = None
    triage: Triage | None = None
    location: EpisodeLocation = Field(default_factory=EpisodeLocation)
    coordination: CoordinationState = Field(default_factory=CoordinationState)
    permissions: LayeredPermissions = Field(default_factory=LayeredPermissions)
    revision: int = 0

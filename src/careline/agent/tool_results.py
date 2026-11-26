from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from careline.agent.state import ConversationPhase
from careline.schemas.callback import CallbackStatus
from careline.schemas.coordination import CoordinationAction
from careline.schemas.episode import FacilityResponse


class Blocked(BaseModel):
    """Report the prerequisites that stopped the requested tool from running."""

    status: Literal["blocked"] = "blocked"
    next_action: CoordinationAction | None = None
    missing_prerequisites: list[str]


class CallProgress(BaseModel):
    """Return the call phase after recording the caller's permission decision."""

    phase: ConversationPhase
    returning_caller: bool
    spoken_response: str | None = None
    next_action: CoordinationAction | None = None


class CareNeedRecorded(BaseModel):
    """Report the current urgency decision and the next step after saving the care need."""

    triage_urgent: bool
    next_action: CoordinationAction


class LocationRecorded(BaseModel):
    """Return the area and landmark that were saved on the episode."""

    spoken_area: str
    landmark: str | None = None


class FacilityConsulted(BaseModel):
    """Return the facility's response, the disclosure outcome, and the next coordination step."""

    facility_id: str
    facility_response: FacilityResponse
    facility_said: str | None = None
    details_shared: bool
    next_action: CoordinationAction
    missing_prerequisites: list[str]


class CallbackState(BaseModel):
    """Return the saved callback request ID and its current status."""

    request_id: str
    status: CallbackStatus


class NextAction(BaseModel):
    """Return the next action and the information or permissions the episode still needs."""

    action: CoordinationAction
    missing_prerequisites: list[str]


class FacilityOffer(BaseModel):
    """Give the voice model the name, address, and available travel estimate for one facility.

    The distance and minutes are worked out from where the caller is, by road
    with current traffic when a live map is used.
    """

    facility_id: str
    name: str
    address: str
    distance_km: float | None = None
    travel_minutes: int | None = None


class FacilityCandidates(BaseModel):
    """Return ranked directory offers before any calls are placed to the facilities."""

    offers: list[FacilityOffer]


class NextFacility(BaseModel):
    """Return the next unused offer, or indicate that the ranked list is exhausted."""

    next_offer: FacilityOffer | None = None
    exhausted: bool


class DestinationAccepted(BaseModel):
    """Return the selected facility and the next action after the choice is saved."""

    status: Literal["accepted"] = "accepted"
    facility_id: str
    name: str
    address: str
    next_action: CoordinationAction
    missing_prerequisites: list[str]


class FacilityDetailsSms(BaseModel):
    """Return the outbox message ID and current status for the facility details text."""

    message_id: str | None = None
    status: str


class CallbackRecord(BaseModel):
    """Summarize where the previous call stopped once the callback recipient is confirmed."""

    care_need: str | None = None
    triage_urgent: bool | None = None
    location: str | None = None
    accepted_facility: str | None = None
    next_action: CoordinationAction


class CallbackPerson(BaseModel):
    """Report whether the intended callback recipient answered and what the agent should say."""

    confirmed: bool
    where_things_stopped: CallbackRecord | None = None
    spoken_response: str | None = None


class SavedCaller(BaseModel):
    """Report whether the person on the call confirmed the saved caller's identity."""

    confirmed: bool
    spoken_response: str | None = None


class CallerDetails(BaseModel):
    """Report whether the caller's contact details were saved to their profile."""

    saved: bool


class HandoffPermission(BaseModel):
    """Report the caller's handoff disclosure decision and the line to speak back."""

    granted: bool
    spoken_response: str

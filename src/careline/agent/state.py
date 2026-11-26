from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum

from careline.schemas.episode import CareEpisode
from careline.schemas.events import EpisodeActor
from careline.schemas.profile import CareLineProfile
from careline.schemas.referral import AcceptedDestination
from careline.schemas.routing import RouteEstimate
from careline.services import Services


class ConversationPhase(StrEnum):
    """Identify the conversation step that controls which tools the backend model can use.

    PERMISSION waits for the caller's answer to the greeting; CALLBACK_CHECK is
    a callback waiting for the person it is for to say it is them; NARRATIVE
    is the call proper; PERMISSION_DECLINED is a caller who refused
    permission for this call, who still gets help finding care.
    """

    PERMISSION = "permission"
    CALLBACK_CHECK = "callback_check"
    NARRATIVE = "narrative"
    PERMISSION_DECLINED = "permission_declined"


class StartupTool(StrEnum):
    """Name the tools available during the opening and identity checks."""

    RECORD_CURRENT_SESSION_PERMISSION = "record_current_session_permission"
    CONFIRM_SAVED_CALLER = "confirm_saved_caller"
    CONFIRM_CALLBACK_PERSON = "confirm_callback_person"


class PermissionDeclinedTool(StrEnum):
    """Name the tools still available after the caller declines current-call permission.

    They still get a facility and a consented handoff, but CareLine keeps
    nothing about them and cannot call them back.
    """

    RECORD_CARE_NEED = "record_care_need"
    RECORD_SPOKEN_LOCATION = "record_spoken_location"
    FIND_FACILITY_CANDIDATES = "find_facility_candidates"
    PROGRESS_TO_NEXT_FACILITY = "progress_to_next_facility"
    RECORD_DESTINATION_CONFIRMATION = "record_destination_confirmation"
    READ_NEXT_COORDINATION_ACTION = "read_next_coordination_action"
    RECORD_HANDOFF_DISCLOSURE_PERMISSION = "record_handoff_disclosure_permission"
    CONSULT_ACCEPTED_FACILITY = "consult_accepted_facility"
    SEND_ACCEPTED_FACILITY_DETAILS = "send_accepted_facility_details"
    READ_FACILITY_DETAILS_DELIVERY = "read_facility_details_delivery"


@dataclass
class CallState:
    """Hold the episode and temporary data that belong to this LiveKit call.

    Attributes:
        services: The application services the call reads and writes through
        episode: The caller's care episode, kept current after every write
        actor: The agent identity recorded on every write
        caller_phone_number: The number the caller is calling from, held only for
            this call so it can be saved if they agree; never written to the episode
        saved_caller: The profile saved under the number this call comes from,
            while CareLine waits for the caller to say they are that person
        returning_caller: Whether the caller said they are the person who saved
            this number, so CareLine may use what it saved for them
        phase: Where the call is
        offered_facility_ids: The facilities offered to the caller on this call
        ranked_facilities: The facilities offering the needed care, quickest to
            reach first, from this call's one map search; None until searched
        accepted_destination: The facility the caller chose and CareLine accepted
        handoff_name: The name the caller wants the facility to expect, given with
            their permission to share; held only for this call
        triage_lock: Runs one triage at a time, in the order the caller spoke
    """

    services: Services
    episode: CareEpisode
    actor: EpisodeActor
    caller_phone_number: str | None = None
    saved_caller: CareLineProfile | None = None
    returning_caller: bool = False
    phase: ConversationPhase = ConversationPhase.PERMISSION
    offered_facility_ids: list[str] = field(default_factory=list)
    ranked_facilities: tuple[RouteEstimate, ...] | None = None
    accepted_destination: AcceptedDestination | None = None
    handoff_name: str | None = None
    triage_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def episode_id(self) -> str:
        """Return the durable episode ID from the current call state."""

        return self.episode.episode_id

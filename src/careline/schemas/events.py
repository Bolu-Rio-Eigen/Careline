from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import JsonValue

from careline.schemas.base import Schema


class EpisodeActorType(StrEnum):
    """Classify the source of an audit event as a caller, agent, or background job."""

    CALLER = "caller"
    AGENT = "agent"
    SYSTEM = "system"


class EpisodeEventType(StrEnum):
    """Identify the actions recorded on the episode timeline."""

    EPISODE_CREATED = "episode_created"
    PERMISSION_RECORDED = "permission_recorded"
    IDENTITY_CONFIRMED = "identity_confirmed"
    CONTEXT_COMMITTED = "context_committed"
    POLICY_DENIED = "policy_denied"
    PROFILE_SAVED = "profile_saved"
    DESTINATION_ACCEPTED = "destination_accepted"
    DESTINATION_CONFIRMATION_RECORDED = "destination_confirmation_recorded"
    REFERRAL_CREATED = "referral_created"
    TRANSFER_PACKET_CREATED = "transfer_packet_created"
    FACILITY_RESPONSE_RECORDED = "facility_response_recorded"
    CALLBACK_REQUESTED = "callback_requested"
    CALLBACK_QUEUED = "callback_queued"
    CALLBACK_ATTEMPT_STARTED = "callback_attempt_started"
    CALLBACK_CONNECTED = "callback_connected"
    CALLBACK_COMPLETED = "callback_completed"
    CALLBACK_NO_ANSWER = "callback_no_answer"
    CALLBACK_FAILED = "callback_failed"
    CALLBACK_CANCELLED = "callback_cancelled"


class EpisodeActor(Schema):
    """Identify the specific actor associated with an episode event."""

    actor_type: EpisodeActorType
    actor_id: str


class EpisodeEventDraft(Schema):
    """Carry an unsequenced audit event to the repository so it can append it to the timeline."""

    event_id: str
    episode_id: str
    event_type: EpisodeEventType
    actor: EpisodeActor
    payload: dict[str, JsonValue]
    occurred_at: datetime
    command_id: str | None = None

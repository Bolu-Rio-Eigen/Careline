from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from careline.schemas.base import Schema
from careline.schemas.events import EpisodeEventType


class CallbackStatus(StrEnum):
    """Describe the states a callback request can occupy from creation to completion.

    REQUESTED waits for the caller to hang up, QUEUED waits to be dialled,
    DIALING is ringing, and CONNECTED is a callback the caller answered.
    """

    REQUESTED = "requested"
    QUEUED = "queued"
    DIALING = "dialing"
    CONNECTED = "connected"
    COMPLETED = "completed"
    NO_ANSWER = "no_answer"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def episode_event(self) -> EpisodeEventType:
        """Return the audit event type associated with this callback transition."""

        if self is CallbackStatus.REQUESTED:
            return EpisodeEventType.CALLBACK_REQUESTED
        if self is CallbackStatus.QUEUED:
            return EpisodeEventType.CALLBACK_QUEUED
        if self is CallbackStatus.DIALING:
            return EpisodeEventType.CALLBACK_ATTEMPT_STARTED
        if self is CallbackStatus.CONNECTED:
            return EpisodeEventType.CALLBACK_CONNECTED
        if self is CallbackStatus.COMPLETED:
            return EpisodeEventType.CALLBACK_COMPLETED
        if self is CallbackStatus.NO_ANSWER:
            return EpisodeEventType.CALLBACK_NO_ANSWER
        if self is CallbackStatus.FAILED:
            return EpisodeEventType.CALLBACK_FAILED
        return EpisodeEventType.CALLBACK_CANCELLED


class CallbackRequest(Schema):
    """Store the episode link, dialing progress, and current status of a return call.

    Attributes:
        request_id: The callback's id
        episode_id: The care episode the callback carries on
        permission_event_id: The caller's permission for this call
        status: Where the callback is
        dial_count: How many times it has been dialled
        room_name: The LiveKit room of the latest dial, once dialled
        created_at: When it was requested
        updated_at: When its status last changed
    """

    request_id: str
    episode_id: str
    permission_event_id: str
    status: CallbackStatus
    dial_count: int
    room_name: str | None
    created_at: datetime
    updated_at: datetime

    def transition(self, target: CallbackStatus, *, at: datetime) -> CallbackRequest:
        """Apply a valid state transition and return the updated callback record.

        A callback is cancelled only before it is dialled. An answered
        callback counts as unanswered when the person it was for never came to
        the phone. One that went unanswered or failed is queued again to retry.

        Args:
            target: The new status
            at: When the change happened

        Raises:
            ValueError: If the callback cannot move from its status to the target
        """

        allowed = False
        if self.status is CallbackStatus.REQUESTED:
            allowed = target in (CallbackStatus.QUEUED, CallbackStatus.CANCELLED)
        if self.status is CallbackStatus.QUEUED:
            allowed = target in (CallbackStatus.DIALING, CallbackStatus.CANCELLED)
        if self.status is CallbackStatus.DIALING:
            allowed = target in (
                CallbackStatus.CONNECTED,
                CallbackStatus.NO_ANSWER,
                CallbackStatus.FAILED,
            )
        if self.status is CallbackStatus.CONNECTED:
            allowed = target in (CallbackStatus.COMPLETED, CallbackStatus.NO_ANSWER)
        if self.status in (CallbackStatus.NO_ANSWER, CallbackStatus.FAILED):
            allowed = target is CallbackStatus.QUEUED
        if not allowed:
            raise ValueError(f"a callback cannot move from {self.status} to {target}")
        return self.model_copy(update={"status": target, "updated_at": at})

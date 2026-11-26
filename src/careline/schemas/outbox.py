from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from careline.schemas.base import Schema


class OutboxStatus(StrEnum):
    """Track an SMS from queued delivery through claim, completion, or dead letter."""

    PENDING = "pending"
    DELIVERING = "delivering"
    DELIVERED = "delivered"
    DEAD_LETTER = "dead_letter"


class OutboxMessageDraft(Schema):
    """Carry the recipient, body, and scheduling information for a new SMS.

    Attributes:
        destination: The caller's phone number; kept only on the message,
            which retention deletes once it is sent or has failed
        available_at: When the text may be sent
    """

    message_id: str
    episode_id: str
    destination: str
    body: str
    available_at: datetime
    max_attempts: int
    created_at: datetime


class OutboxMessage(Schema):
    """Represent the stored SMS along with its lease, attempts, and delivery result.

    Attributes:
        attempts: Failed sends so far
        lease_owner: The worker sending it now, if any
        lease_expires_at: When that worker's claim runs out
        last_error_type: Why the last send failed, if it did
    """

    message_id: str
    episode_id: str
    destination: str
    body: str
    status: OutboxStatus
    attempts: int
    max_attempts: int
    available_at: datetime
    created_at: datetime
    updated_at: datetime
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    last_error_type: str | None = None

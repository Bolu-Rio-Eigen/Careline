from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from careline.schemas.base import Schema


class ReferralStatus(StrEnum):
    """Track the recorded state of the disclosure made to a facility."""

    INFORMATION_SHARED = "information_shared"


class AcceptedDestinationStatus(StrEnum):
    """Distinguish the current destination from an earlier choice that was superseded."""

    ACTIVE = "active"
    SUPERSEDED = "superseded"


class AcceptedDestination(Schema):
    """Record the facility the caller selected and its status for the episode.

    Attributes:
        accepted_destination_id: The choice's id
        facility_id: The facility chosen
        accepted_at: When the caller chose it
        status: ACTIVE until the caller moves on to another facility
        updated_at: When the status last changed
    """

    accepted_destination_id: str
    facility_id: str
    accepted_at: datetime
    status: AcceptedDestinationStatus = AcceptedDestinationStatus.ACTIVE
    updated_at: datetime | None = None


class Referral(Schema):
    """Store the referral created after the permitted details were shared.

    Attributes:
        referral_id: The referral's id
        episode_id: The episode it belongs to
        destination: The facility the details were shared with
        status: INFORMATION_SHARED for referrals made on the facility call
        created_at: When the details were shared
        updated_at: When the status last changed
    """

    referral_id: str
    episode_id: str
    destination: AcceptedDestination
    status: ReferralStatus
    created_at: datetime
    updated_at: datetime | None = None


class DestinationConfirmation(Schema):
    """Track the explicitly confirmed facility choice for the episode audit trail.

    Attributes:
        confirmation_id: The record's id
        episode_id: The episode the choice belongs to
        facility_id: The facility chosen
        actor_id: The agent that recorded the choice
        source_turn_id: The tool call the choice was recorded in
        created_at: When the choice was recorded
    """

    confirmation_id: str
    episode_id: str
    facility_id: str
    actor_id: str
    source_turn_id: str
    created_at: datetime

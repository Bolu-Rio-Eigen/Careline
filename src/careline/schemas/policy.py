from __future__ import annotations

from enum import StrEnum

from careline.schemas.base import Schema
from careline.schemas.episode import CareEpisode
from careline.schemas.events import EpisodeActor


class CareAction(StrEnum):
    """Identify the operations that require a decision from the authorization policy."""

    SAVE_PROFILE = "save_profile"
    CREATE_REFERRAL = "create_referral"
    REQUEST_CALLBACK = "request_callback"


class PolicyDenialCode(StrEnum):
    """Classify the condition that prevented an action from being allowed."""

    PERMISSION_REQUIRED = "permission_required"
    IDENTITY_REQUIRED = "identity_required"
    DESTINATION_REQUIRED = "destination_required"
    FACILITY_NOT_CONFIRMED = "facility_not_confirmed"


class PolicyContext(Schema):
    """Collect the episode facts the authorization rule reads when deciding an action.

    Attributes:
        episode: The caller's episode
        actor: Who is acting
        requested_profile_user_id: For saving a profile, whose profile it is
    """

    episode: CareEpisode
    actor: EpisodeActor
    requested_profile_user_id: str | None = None


class PolicyDenial(Schema):
    """Return the policy denial code and the associated reason."""

    code: PolicyDenialCode
    reason: str

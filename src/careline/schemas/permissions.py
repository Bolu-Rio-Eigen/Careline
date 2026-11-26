from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field

from careline.schemas.base import Schema


class PermissionPurpose(StrEnum):
    """Identify the exact use of caller information covered by a permission decision.

    CURRENT_SESSION covers help on this call. PROFILE_PERSISTENCE covers
    keeping the phone number and name. HANDOFF_DISCLOSURE covers sharing
    details with the selected facility. FUTURE_COMMUNICATIONS covers the
    text with the facility's details.
    """

    CURRENT_SESSION = "current_session"
    PROFILE_PERSISTENCE = "profile_persistence"
    HANDOFF_DISCLOSURE = "handoff_disclosure"
    FUTURE_COMMUNICATIONS = "future_communications"


class PermissionDecision(StrEnum):
    """Represent whether the caller granted or declined this permission."""

    GRANTED = "granted"
    DENIED = "denied"


class PermissionGrant(Schema):
    """Record one permission decision and the episode context it came from.

    Attributes:
        purpose: What they were asked
        decision: Their answer
        decided_at: When they answered
        event_id: The tool call the answer was recorded in
    """

    purpose: PermissionPurpose
    decision: PermissionDecision
    decided_at: datetime
    event_id: str


class LayeredPermissions(Schema):
    """Keep the latest decision per purpose and require an affirmative grant before allowing use."""

    grants: dict[PermissionPurpose, PermissionGrant] = Field(default_factory=dict)

    def allows(self, purpose: PermissionPurpose) -> bool:
        """Check whether the latest recorded decision grants the requested purpose.

        Args:
            purpose: The purpose to check
        """

        grant = self.grants.get(purpose)
        if grant is None:
            return False
        return grant.decision is PermissionDecision.GRANTED

    def record(self, grant: PermissionGrant) -> LayeredPermissions:
        """Replace the earlier answer for this permission purpose in a new record.

        Args:
            grant: The caller's new answer
        """

        updated = dict(self.grants)
        updated[grant.purpose] = grant
        return LayeredPermissions(grants=updated)

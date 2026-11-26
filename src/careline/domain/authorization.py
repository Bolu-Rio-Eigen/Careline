from __future__ import annotations

from careline.schemas.episode import FacilityResponse, IdentityStatus
from careline.schemas.permissions import PermissionPurpose
from careline.schemas.policy import CareAction, PolicyContext, PolicyDenial, PolicyDenialCode


def policy_denial(action: CareAction, context: PolicyContext) -> PolicyDenial | None:
    """Check the action against the episode's identity, permissions, and facility response.

    Args:
        action: What CareLine is about to do
        context: The episode and who is acting
    """

    episode = context.episode
    permissions = episode.permissions
    confirmed = episode.caller.identity_status is IdentityStatus.CONFIRMED
    if action is CareAction.SAVE_PROFILE:
        if not permissions.allows(PermissionPurpose.PROFILE_PERSISTENCE):
            return PolicyDenial(
                code=PolicyDenialCode.PERMISSION_REQUIRED,
                reason="profile persistence permission has not been granted",
            )
        if not confirmed:
            return PolicyDenial(
                code=PolicyDenialCode.IDENTITY_REQUIRED,
                reason="profile saving requires a confirmed caller",
            )
        if episode.caller.careline_user_id != context.requested_profile_user_id:
            return PolicyDenial(
                code=PolicyDenialCode.IDENTITY_REQUIRED,
                reason="profile identity does not match the confirmed caller",
            )
    if action is CareAction.CREATE_REFERRAL:
        if episode.coordination.accepted_destination_id is None:
            return PolicyDenial(
                code=PolicyDenialCode.DESTINATION_REQUIRED,
                reason="accepted destination is required",
            )
        if not permissions.allows(PermissionPurpose.HANDOFF_DISCLOSURE):
            return PolicyDenial(
                code=PolicyDenialCode.PERMISSION_REQUIRED,
                reason="handoff disclosure is not authorized",
            )
        # Allow disclosure after the selected facility confirms it can receive the caller.
        if episode.coordination.facility_response is not FacilityResponse.CAN_RECEIVE:
            return PolicyDenial(
                code=PolicyDenialCode.FACILITY_NOT_CONFIRMED,
                reason="the accepted facility has not confirmed it can receive the caller",
            )
    if action is CareAction.REQUEST_CALLBACK:
        if not permissions.allows(PermissionPurpose.CURRENT_SESSION):
            return PolicyDenial(
                code=PolicyDenialCode.PERMISSION_REQUIRED,
                reason="callback requires current-session permission",
            )
    return None

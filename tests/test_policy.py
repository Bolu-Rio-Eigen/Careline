from __future__ import annotations

from datetime import UTC, datetime

from careline.domain.authorization import policy_denial
from careline.schemas.episode import (
    CallerContext,
    CareEpisode,
    CoordinationState,
    FacilityResponse,
    IdentityStatus,
)
from careline.schemas.events import EpisodeActor, EpisodeActorType
from careline.schemas.permissions import (
    LayeredPermissions,
    PermissionDecision,
    PermissionGrant,
    PermissionPurpose,
)
from careline.schemas.policy import CareAction, PolicyContext, PolicyDenialCode


def episode(
    granted: tuple[PermissionPurpose, ...] = (),
    response: FacilityResponse | None = None,
    confirmed_user: str | None = None,
) -> CareEpisode:
    """Construct the minimum episode context needed to exercise the authorization rule.

    Args:
        granted: The purposes the caller said yes to
        response: What the accepted facility said, if it was called
        confirmed_user: The caller's profile, if they are confirmed
    """

    permissions = LayeredPermissions()
    for purpose in granted:
        permissions = permissions.record(
            PermissionGrant(
                purpose=purpose,
                decision=PermissionDecision.GRANTED,
                decided_at=datetime.now(UTC),
                event_id=f"grant-{purpose.value}",
            )
        )
    caller = CallerContext(phone_lookup_key="lookup")
    if confirmed_user is not None:
        caller = CallerContext(
            phone_lookup_key="lookup",
            identity_status=IdentityStatus.CONFIRMED,
            careline_user_id=confirmed_user,
        )
    return CareEpisode(
        episode_id="episode",
        call_session_id="call",
        caller=caller,
        coordination=CoordinationState(
            accepted_destination_id="destination", facility_response=response
        ),
        permissions=permissions,
    )


def denial_code(
    action: CareAction, of: CareEpisode, profile_user: str | None = None
) -> PolicyDenialCode | None:
    """Return the denial code for the action, or None when the rule permits it.

    Args:
        action: The action to check
        of: The episode
        profile_user: For saving a profile, whose profile it is
    """

    actor = EpisodeActor(actor_type=EpisodeActorType.AGENT, actor_id="test")
    denial = policy_denial(
        action, PolicyContext(episode=of, actor=actor, requested_profile_user_id=profile_user)
    )
    if denial is None:
        return None
    return denial.code


def test_details_go_only_to_a_facility_that_said_yes() -> None:
    shared = (PermissionPurpose.HANDOFF_DISCLOSURE,)

    assert denial_code(CareAction.CREATE_REFERRAL, episode(shared, None)) is (
        PolicyDenialCode.FACILITY_NOT_CONFIRMED
    )
    assert (
        denial_code(CareAction.CREATE_REFERRAL, episode(shared, FacilityResponse.CANNOT_RECEIVE))
        is PolicyDenialCode.FACILITY_NOT_CONFIRMED
    )
    assert (
        denial_code(CareAction.CREATE_REFERRAL, episode(shared, FacilityResponse.CAN_RECEIVE))
        is None
    )


def test_details_are_never_shared_without_permission() -> None:
    assert (
        denial_code(CareAction.CREATE_REFERRAL, episode((), FacilityResponse.CAN_RECEIVE))
        is PolicyDenialCode.PERMISSION_REQUIRED
    )


def test_a_profile_is_saved_only_for_the_confirmed_caller() -> None:
    allowed = episode((PermissionPurpose.PROFILE_PERSISTENCE,), confirmed_user="user-1")

    assert denial_code(CareAction.SAVE_PROFILE, allowed, profile_user="user-1") is None
    assert denial_code(CareAction.SAVE_PROFILE, allowed, profile_user="user-2") is (
        PolicyDenialCode.IDENTITY_REQUIRED
    )
    unconfirmed = episode((PermissionPurpose.PROFILE_PERSISTENCE,))
    assert denial_code(CareAction.SAVE_PROFILE, unconfirmed, profile_user="user-1") is (
        PolicyDenialCode.IDENTITY_REQUIRED
    )


def test_a_callback_needs_permission_for_this_call() -> None:
    assert denial_code(CareAction.REQUEST_CALLBACK, episode()) is (
        PolicyDenialCode.PERMISSION_REQUIRED
    )
    allowed = episode((PermissionPurpose.CURRENT_SESSION,))
    assert denial_code(CareAction.REQUEST_CALLBACK, allowed) is None

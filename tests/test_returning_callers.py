from __future__ import annotations

from careline.schemas.episode import IdentityStatus
from careline.schemas.events import EpisodeActor
from careline.services import Services
from tests.conftest import Call, start_call

PHONE = "+2348030000030"


async def saved_then_called_again(services: Services, actor: EpisodeActor) -> Call:
    """Save a caller profile on the first call and open a second call from the same number.

    Args:
        services: The services the calls use
        actor: The agent identity
    """

    first = await start_call(services, actor, PHONE)
    await first.tool("record_current_session_permission", consented=True)
    saved = await first.tool("save_caller_details", consented=True, name="Ada")
    assert saved == {"saved": True}

    second = await start_call(services, actor, PHONE)
    profile = await services.profiles.find_saved_caller(second.state.episode_id)
    assert profile is not None
    second.state.saved_caller = profile
    await second.agent._refresh_tools(second.state)
    return second


async def test_a_saved_caller_who_says_yes_is_recognised(
    services: Services, actor: EpisodeActor
) -> None:
    second = await saved_then_called_again(services, actor)

    result = await second.tool("confirm_saved_caller", is_them=True)

    assert result["confirmed"] is True
    assert "Ada" in result["spoken_response"]
    assert second.state.episode.caller.identity_status is IdentityStatus.CONFIRMED
    assert second.state.returning_caller is True


async def test_someone_else_on_a_shared_phone_is_treated_as_new(
    services: Services, actor: EpisodeActor
) -> None:
    second = await saved_then_called_again(services, actor)

    result = await second.tool("confirm_saved_caller", is_them=False)

    assert result["confirmed"] is False
    assert second.state.episode.caller.identity_status is IdentityStatus.UNRESOLVED
    assert "confirm_saved_caller" not in second.offered_tools()


async def test_nothing_is_kept_when_the_caller_says_no(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000031")
    await call.tool("record_current_session_permission", consented=True)

    result = await call.tool("save_caller_details", consented=False, name="Bisi")

    assert result == {"saved": False}
    assert await services.profiles.find_saved_caller(call.state.episode_id) is None

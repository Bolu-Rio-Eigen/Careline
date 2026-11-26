from __future__ import annotations

import pytest

from careline.application.errors import SafetyGateError
from careline.schemas.callback import CallbackStatus
from careline.schemas.care import CareCapability
from careline.schemas.events import EpisodeActor
from careline.services import Services
from tests.conftest import Call, FakeClock, FakeDialer, start_call


async def saved_caller(services: Services, actor: EpisodeActor, phone: str) -> Call:
    """Create a call whose confirmed profile has a phone number available for callback.

    Args:
        services: The services the call uses
        actor: The agent identity
        phone: The caller's number
    """

    call = await start_call(services, actor, phone)
    await call.tool("record_current_session_permission", consented=True)
    await call.tool("save_caller_details", consented=True, name="Ada")
    return call


async def callbacks_on(services: Services, call: Call) -> list[CallbackStatus]:
    """Return the saved callback statuses in creation order for the episode under test.

    Args:
        services: The services the call uses
        call: The call
    """

    statuses: list[CallbackStatus] = []
    for request in await services.repository.list_episode_callback_requests(call.state.episode_id):
        statuses.append(request.status)
    return statuses


async def test_a_caller_with_no_saved_number_cannot_ask_for_a_callback(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000040")
    await call.tool("record_current_session_permission", consented=True)

    with pytest.raises(SafetyGateError, match="saved phone number"):
        await call.tool("request_callback")


async def test_a_requested_callback_is_queued_when_the_caller_hangs_up(
    services: Services, actor: EpisodeActor
) -> None:
    call = await saved_caller(services, actor, "+2348030000041")
    requested = await call.tool("request_callback")
    assert requested["status"] == CallbackStatus.REQUESTED

    await services.callbacks.caller_hung_up(call.state.episode_id, actor=actor)

    assert await callbacks_on(services, call) == [CallbackStatus.QUEUED]


async def test_a_call_dropped_mid_care_queues_one_callback(
    services: Services, actor: EpisodeActor
) -> None:
    call = await saved_caller(services, actor, "+2348030000042")
    await call.tool(
        "record_care_need",
        summary="bleeding since morning",
        required_capability=CareCapability.MATERNITY_URGENT,
    )

    await services.callbacks.caller_hung_up(call.state.episode_id, actor=actor)
    await services.callbacks.caller_hung_up(call.state.episode_id, actor=actor)

    assert await callbacks_on(services, call) == [CallbackStatus.QUEUED]


async def test_a_callback_can_be_cancelled_before_it_is_dialled(
    services: Services, actor: EpisodeActor
) -> None:
    call = await saved_caller(services, actor, "+2348030000043")
    requested = await call.tool("request_callback")

    cancelled = await call.tool("cancel_callback", request_id=requested["request_id"])

    assert cancelled["status"] == CallbackStatus.CANCELLED


async def test_an_answered_callback_rings_the_saved_number_and_completes(
    services: Services, actor: EpisodeActor
) -> None:
    call = await saved_caller(services, actor, "+2348030000044")
    requested = await call.tool("request_callback")
    await services.callbacks.caller_hung_up(call.state.episode_id, actor=actor)
    dialer = FakeDialer(CallbackStatus.CONNECTED)
    services.callbacks._dialer = dialer

    dialled = await services.callbacks.dispatch_due()
    await services.callbacks.callback_ended(requested["request_id"], reached=True, actor=actor)

    assert dialled == 1
    assert dialer.dials == [("+2348030000044", requested["request_id"])]
    assert await callbacks_on(services, call) == [CallbackStatus.COMPLETED]


async def test_an_unanswered_callback_is_retried_until_the_dial_limit(
    services: Services, actor: EpisodeActor
) -> None:
    call = await saved_caller(services, actor, "+2348030000045")
    await call.tool("request_callback")
    await services.callbacks.caller_hung_up(call.state.episode_id, actor=actor)
    dialer = FakeDialer(CallbackStatus.NO_ANSWER)
    clock = FakeClock()
    services.callbacks._dialer = dialer
    services.callbacks._clock = clock

    for _ in range(5):
        await services.callbacks.dispatch_due()
        clock.advance(minutes=20)

    assert len(dialer.dials) == services.settings.callback_max_dials
    assert await callbacks_on(services, call) == [CallbackStatus.NO_ANSWER]

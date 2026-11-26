from __future__ import annotations

import pytest

from careline.application.errors import SafetyGateError
from careline.schemas.care import CareCapability
from careline.schemas.coordination import CoordinationAction
from careline.schemas.events import EpisodeActor
from careline.services import Services
from tests.conftest import start_call


async def test_routine_antenatal_care_is_refused_on_an_urgent_call(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000010")
    await call.triage(urgent=0.6, unclear=0.1)

    with pytest.raises(SafetyGateError, match="urgent care"):
        await call.tool(
            "record_care_need",
            summary="wants to register",
            required_capability=CareCapability.FIRST_ANC_REGISTRATION,
        )


async def test_a_call_turning_urgent_asks_for_an_urgent_care_need(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000011")
    await call.tool("record_current_session_permission", consented=True)
    await call.tool(
        "record_care_need",
        summary="first antenatal visit, feeling fine",
        required_capability=CareCapability.FIRST_ANC_REGISTRATION,
    )

    await call.triage(urgent=0.35, unclear=0.1)
    next_step = await call.tool("read_next_coordination_action")

    assert next_step["action"] == CoordinationAction.COLLECT_CARE_GOAL
    assert next_step["missing_prerequisites"] == ["urgent_care_need"]


async def test_changing_the_kind_of_care_drops_the_chosen_facility(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000012")
    await call.tool("record_current_session_permission", consented=True)
    await call.tool(
        "record_care_need",
        summary="first antenatal visit",
        required_capability=CareCapability.FIRST_ANC_REGISTRATION,
    )
    await call.tool("record_spoken_location", spoken_area="Ogba")
    found = await call.tool("find_facility_candidates")
    await call.tool(
        "record_destination_confirmation", facility_id=found["offers"][0]["facility_id"]
    )

    result = await call.tool(
        "record_care_need",
        summary="bleeding since morning, seven months pregnant",
        required_capability=CareCapability.MATERNITY_URGENT,
    )

    assert call.state.episode.coordination.accepted_destination_id is None
    assert call.state.accepted_destination is None
    assert result["next_action"] == CoordinationAction.CONFIRM_DESTINATION


async def test_a_calm_antenatal_caller_follows_the_usual_handoff_steps(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000013")
    await call.tool("record_current_session_permission", consented=True)
    await call.triage(urgent=0.05, unclear=0.05)
    await call.tool(
        "record_care_need",
        summary="about four months pregnant, wants to start antenatal care",
        required_capability=CareCapability.FIRST_ANC_REGISTRATION,
    )
    await call.tool("record_spoken_location", spoken_area="Ogba")
    found = await call.tool("find_facility_candidates")

    chosen = await call.tool(
        "record_destination_confirmation", facility_id=found["offers"][0]["facility_id"]
    )

    assert chosen["next_action"] == CoordinationAction.REQUEST_HANDOFF_PERMISSION

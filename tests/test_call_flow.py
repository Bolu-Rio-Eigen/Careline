from __future__ import annotations

import pytest
from sqlalchemy import select

import careline.agent.livekit_agent as agent_module
from careline.agent.state import ConversationPhase, PermissionDeclinedTool
from careline.config import Settings
from careline.infrastructure.models import TransferPacketRow
from careline.schemas.care import CareCapability
from careline.schemas.coordination import CoordinationAction, FacilityCallResult
from careline.schemas.episode import CareGoal, FacilityResponse
from careline.schemas.events import EpisodeActor
from careline.schemas.routing import FacilityRecord
from careline.services import Services
from tests.conftest import Call, start_call


class FacilityLine:
    """Capture facility consultations and return the answers prepared by the test."""

    def __init__(self) -> None:
        """Initialize the fake facility line with an empty response queue."""

        self.answers: list[FacilityCallResult] = []
        self.told: list[tuple[str, str | None]] = []

    async def call(
        self,
        settings: Settings,
        facility: FacilityRecord,
        care_goal: CareGoal,
        caller_details: str | None,
    ) -> FacilityCallResult:
        """Capture the details passed to the facility and return its next scripted response.

        Args:
            settings: Settings, not used
            facility: The facility called
            care_goal: The care need, not used
            caller_details: What would be read to the facility once it says yes
        """

        self.told.append((facility.facility_id, caller_details))
        return self.answers.pop(0)


@pytest.fixture
def facility_line(monkeypatch: pytest.MonkeyPatch) -> FacilityLine:
    """Patch the facility consultation boundary with the test line."""

    line = FacilityLine()
    monkeypatch.setattr(agent_module, "call_facility", line.call)
    return line


async def chosen_facility(call: Call) -> list[str]:
    """Run a test call until the caller confirms a facility for the episode.

    Args:
        call: The call to drive

    Returns:
        The offered facility ids, nearest first
    """

    await call.tool("record_current_session_permission", consented=True)
    await call.tool(
        "record_care_need",
        summary="seven months pregnant, bleeding since this morning",
        required_capability=CareCapability.MATERNITY_URGENT,
    )
    await call.tool("record_spoken_location", spoken_area="Ogba", landmark="Ogba market")
    found = await call.tool("find_facility_candidates")
    offered = [offer["facility_id"] for offer in found["offers"]]
    await call.tool("record_destination_confirmation", facility_id=offered[0])
    return offered


async def test_details_are_shared_only_after_the_facility_says_yes(
    services: Services, actor: EpisodeActor, facility_line: FacilityLine
) -> None:
    call = await start_call(services, actor, "+2348030000020")
    offered = await chosen_facility(call)
    await call.tool("record_handoff_disclosure_permission", consented=True, name="Ada Okafor")

    facility_line.answers.append(
        FacilityCallResult(
            response=FacilityResponse.CANNOT_RECEIVE, summary="Full.", details_shared=False
        )
    )
    refused = await call.tool("consult_accepted_facility")
    assert refused["next_action"] == CoordinationAction.CHOOSE_ANOTHER_FACILITY
    assert refused["details_shared"] is False

    await call.tool("record_destination_confirmation", facility_id=offered[1])
    facility_line.answers.append(
        FacilityCallResult(
            response=FacilityResponse.CAN_RECEIVE, summary="Send her.", details_shared=True
        )
    )
    accepted = await call.tool("consult_accepted_facility")

    assert accepted["details_shared"] is True
    assert accepted["next_action"] == CoordinationAction.HANDOFF_DELIVERED
    told = facility_line.told[1][1]
    assert told is not None
    assert "Ada Okafor" in told
    assert "bleeding since this morning" in told
    async with services.repository._sessions() as session:
        packet = await session.scalar(select(TransferPacketRow))
    assert packet is not None
    assert packet.shared_details == told


async def test_nothing_is_shared_without_the_callers_permission(
    services: Services, actor: EpisodeActor, facility_line: FacilityLine
) -> None:
    call = await start_call(services, actor, "+2348030000021")
    await chosen_facility(call)
    await call.tool("record_handoff_disclosure_permission", consented=False)
    facility_line.answers.append(
        FacilityCallResult(
            response=FacilityResponse.CAN_RECEIVE, summary="Yes.", details_shared=False
        )
    )

    result = await call.tool("consult_accepted_facility")

    assert facility_line.told[0][1] is None
    assert result["details_shared"] is False
    assert result["next_action"] == CoordinationAction.COMPLETE_WITHOUT_REFERRAL


async def test_the_facility_is_not_called_before_the_share_question(
    services: Services, actor: EpisodeActor, facility_line: FacilityLine
) -> None:
    call = await start_call(services, actor, "+2348030000022")
    await chosen_facility(call)

    blocked = await call.tool("consult_accepted_facility")

    assert blocked["status"] == "blocked"
    assert blocked["next_action"] == CoordinationAction.REQUEST_HANDOFF_PERMISSION
    assert facility_line.told == []


async def test_only_a_facility_offered_on_this_call_can_be_chosen(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000023")
    await call.tool("record_current_session_permission", consented=True)

    blocked = await call.tool("record_destination_confirmation", facility_id="FAC-OGBA-BLUECROSS")

    assert blocked["missing_prerequisites"] == ["facility_offered_on_this_call"]


async def test_a_caller_who_declines_still_gets_help_finding_care(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000024")

    result = await call.tool("record_current_session_permission", consented=False)

    assert result["phase"] == ConversationPhase.PERMISSION_DECLINED
    offered = call.offered_tools()
    assert offered == {tool.value for tool in PermissionDeclinedTool}
    assert "save_caller_details" not in offered
    assert "request_callback" not in offered


async def test_the_facility_details_text_goes_to_the_callers_phone(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000025")
    await chosen_facility(call)

    sent = await call.tool("send_accepted_facility_details", consented=True)

    message = await services.repository.get_outbox_message(sent["message_id"])
    assert message is not None
    assert message.destination == "+2348030000025"
    accepted = call.state.accepted_destination
    assert accepted is not None
    for facility in services.facilities:
        if facility.facility_id == accepted.facility_id:
            assert facility.name in message.body
    status = await call.tool("read_facility_details_delivery", message_id=sent["message_id"])
    assert status["status"] == "pending"

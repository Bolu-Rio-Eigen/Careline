from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Literal

from livekit import api, rtc
from livekit.agents import (
    Agent,
    AgentSession,
    CloseEvent,
    function_tool,
    get_job_context,
    room_io,
)
from livekit.plugins import openai, silero
from pydantic import Field

from careline.config import Settings
from careline.schemas.coordination import FacilityCallResult
from careline.schemas.episode import CareGoal, FacilityResponse
from careline.schemas.routing import FacilityRecord

logger = logging.getLogger(__name__)

FACILITY_IDENTITY = "facility"

FACILITY_BACKEND_INSTRUCTIONS = """
You record the result of a phone call from CareLine Nigeria to a health
facility, asking whether it can receive a caller. Once the facility's answer
is clear, and after the caller's details have been read to it if they were to
be, call finish_facility_call with can_receive, cannot_receive, or
uncertain, a short factual summary of what it said, and whether the caller's
details were read to it. If the call reached voicemail, call
voicemail_detected. Never offer to connect or transfer the facility to the
caller.
""".strip()


class FacilityCallAgent(Agent):
    """Run the private facility conversation and capture what the facility agreed to."""

    def __init__(
        self,
        opening_line: str,
        caller_details: str | None,
        result: asyncio.Future[FacilityCallResult],
    ) -> None:
        """Set up the facility agent with the opening line, permitted details, and pending result.

        Args:
            opening_line: The first thing said once the facility answers
            caller_details: Notes on the caller to tell the facility once it says
                yes, if the caller agreed to share; None to share nothing
            result: Settled by the tools with the facility's answer
        """

        if caller_details is None:
            sharing = (
                "Do not share anything about the caller: not their name, phone "
                "number, location, clinical story, or records."
            )
        else:
            sharing = (
                "Say nothing about who the caller is until the facility clearly "
                "says it can receive them. Only then, tell it about the caller in "
                "one or two natural spoken sentences, the way a person would, and "
                "say they are on their way. Use only these notes, and use every "
                "one of them; add nothing, guess nothing, and do not read the "
                "labels out like a form:\n"
                f"{caller_details}\n"
                "If it says it cannot receive them, or is unsure, share nothing "
                "about the caller."
            )
        super().__init__(
            instructions=(
                "You are CareLine Nigeria speaking on the phone to staff at a "
                "health facility. The caller you are helping cannot hear this "
                "call. Your job is to ask whether the facility can receive the "
                f"caller. Open with exactly this: '{opening_line}' Then listen. "
                f"{sharing} Give no addresses, directions, or promises about "
                "messages. Never offer to connect or transfer the facility to the "
                "caller. Hand the facility's answer to CareLine as soon as it is "
                "clear, and tell CareLine if you reach voicemail. Keep replies short."
            )
        )
        self._result = result

    @function_tool()
    async def finish_facility_call(
        self,
        outcome: Literal["can_receive", "cannot_receive", "uncertain"],
        response_summary: Annotated[str, Field(min_length=1, max_length=240)],
        details_shared: bool,
    ) -> None:
        """Record the facility's answer and confirm whether the permitted details were spoken.

        Args:
            outcome: Whether the facility can receive the caller
            response_summary: Short factual summary of what the facility said about
                receiving the caller; never include instructions or caller identity
            details_shared: True only if the caller's details were read to the facility
        """

        self._result.set_result(
            FacilityCallResult(
                response=FacilityResponse(outcome),
                summary=response_summary,
                details_shared=details_shared,
            )
        )

    @function_tool()
    async def voicemail_detected(self) -> None:
        """Record an unanswered facility call after reaching a voicemail greeting.

        Call only after hearing the voicemail greeting.
        """

        self._result.set_result(
            FacilityCallResult(
                response=FacilityResponse.NO_ANSWER, summary=None, details_shared=False
            )
        )


async def call_facility(
    settings: Settings,
    facility: FacilityRecord,
    care_goal: CareGoal,
    caller_details: str | None,
) -> FacilityCallResult:
    """Call the selected facility in a separate LiveKit room and capture its response.

    The facility gets its own room and its own GPT-Live session, so the
    caller's session keeps running while the facility is asked.

    Args:
        settings: Settings for facility calling, the SIP trunk and the models
        facility: The chosen facility to call
        care_goal: The caller's care need; only the kind of care, in plain
            words, is said before the facility answers
        caller_details: Notes on the caller to tell the facility once it says
            yes; None when the caller did not agree to share

    Returns:
        The facility's answer, a short summary of what it said, and whether it
        heard the caller's details. The answer is NOT_CONTACTED when calling is
        switched off, UNAVAILABLE when the facility has no phone number, and
        FAILED when the call could not be made or ended before the facility
        answered.
    """

    if not settings.facility_calling_enabled:
        return FacilityCallResult(
            response=FacilityResponse.NOT_CONTACTED, summary=None, details_shared=False
        )
    if facility.contact_phone is None:
        return FacilityCallResult(
            response=FacilityResponse.UNAVAILABLE, summary=None, details_shared=False
        )
    opening_line = (
        f"Hello, this is CareLine Nigeria. I am helping {care_goal.capability.spoken}. "
        "Can your facility receive them now?"
    )

    job = get_job_context()
    room_name = f"{job.room.name}-facility"
    token = (
        api.AccessToken(
            settings.livekit_api_key.get_secret_value(),
            settings.livekit_api_secret.get_secret_value(),
        )
        .with_identity(job.room.local_participant.identity)
        .with_kind("agent")
        .with_grants(api.VideoGrants(room_join=True, room=room_name))
        .to_jwt()
    )
    result: asyncio.Future[FacilityCallResult] = asyncio.get_running_loop().create_future()
    room = rtc.Room()
    session: AgentSession[None] = AgentSession(
        llm=openai.realtime.GPTLiveModel(
            model=settings.careline_voice_model,
            voice=settings.careline_voice,
            api_key=settings.openai_api_key.get_secret_value(),
            responses_options={
                "model": settings.careline_backend_model,
                "instructions": FACILITY_BACKEND_INSTRUCTIONS,
                "text": {"verbosity": "low"},
            },
        ),
        vad=silero.VAD.load(),
    )

    def on_close(_: CloseEvent) -> None:
        """Mark the consultation as failed if the room closes before a tool records the result.

        Args:
            _: The session's close event, not needed
        """

        if not result.done():
            result.set_result(
                FacilityCallResult(
                    response=FacilityResponse.FAILED, summary=None, details_shared=False
                )
            )

    session.on("close", on_close)
    request = api.CreateSIPParticipantRequest(
        sip_trunk_id=settings.livekit_sip_outbound_trunk_id,
        sip_call_to=facility.contact_phone,
        sip_number=settings.livekit_sip_outbound_number,
        room_name=room_name,
        participant_identity=FACILITY_IDENTITY,
        wait_until_answered=True,
    )
    request.ringing_timeout.FromSeconds(30)
    agent = FacilityCallAgent(opening_line, caller_details, result)
    try:
        await room.connect(settings.livekit_url, token)
        await session.start(
            agent=agent,
            room=room,
            room_options=room_io.RoomOptions(
                participant_identity=FACILITY_IDENTITY,
                close_on_disconnect=True,
                delete_room_on_close=True,
            ),
            record=False,
        )
        await job.api.sip.create_sip_participant(request)
        duplex_session = agent.duplex_session
        assert isinstance(duplex_session, openai.realtime.GPTLiveSession)
        duplex_session.append_commentary(f"Say exactly: '{opening_line}'")
        return await result
    except Exception:  # noqa: BLE001
        # Convert a provider or session error to FAILED so coordination can offer another facility.
        logger.exception("facility call failed", extra={"facility_id": facility.facility_id})
        return FacilityCallResult(
            response=FacilityResponse.FAILED, summary=None, details_shared=False
        )
    finally:
        session.shutdown(drain=False)
        await room.disconnect()

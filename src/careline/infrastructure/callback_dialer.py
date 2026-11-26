from __future__ import annotations

from livekit import api

from careline.config import Settings
from careline.schemas.callback import CallbackStatus

CALLER_IDENTITY = "caller"

# Treat timeout, temporary unavailability, busy, cancellation, and decline as unanswered dials.
UNANSWERED_SIP_CODES = (408, 480, 486, 487, 600, 603)


class LiveKitCallbackDialer:
    """Dispatch the agent into a new room and dial the recipient over outbound SIP."""

    def __init__(self, settings: Settings) -> None:
        """Configure the LiveKit API connection and the caller ID used for outbound SIP.

        Args:
            settings: Settings holding the LiveKit credentials, agent name and trunk
        """

        self._settings = settings

    async def dial(self, room_name: str, phone_number: str, request_id: str) -> CallbackStatus:
        """Dispatch the agent with the callback ID and wait for the dial outcome.

        The agent is dispatched first so it is in the room when the caller
        answers. When the caller does not answer the room is deleted, which
        ends the agent's job.

        Args:
            room_name: The room the callback call takes place in
            phone_number: The caller's saved phone number
            request_id: Passed to the agent as job metadata

        Returns:
            CONNECTED when the caller answered, NO_ANSWER when they did not or
            were busy, and FAILED for any other SIP failure
        """

        settings = self._settings
        request = api.CreateSIPParticipantRequest(
            sip_trunk_id=settings.livekit_sip_outbound_trunk_id,
            sip_call_to=phone_number,
            sip_number=settings.livekit_sip_outbound_number,
            room_name=room_name,
            participant_identity=CALLER_IDENTITY,
            wait_until_answered=True,
        )
        request.ringing_timeout.FromSeconds(30)
        async with api.LiveKitAPI(
            settings.livekit_http_url,
            settings.livekit_api_key.get_secret_value(),
            settings.livekit_api_secret.get_secret_value(),
        ) as livekit:
            await livekit.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(
                    agent_name=settings.careline_agent_name,
                    room=room_name,
                    metadata=request_id,
                )
            )
            try:
                await livekit.sip.create_sip_participant(request)
            except api.SipCallError as error:
                await livekit.room.delete_room(api.DeleteRoomRequest(room=room_name))
                if error.sip_status_code in UNANSWERED_SIP_CODES:
                    return CallbackStatus.NO_ANSWER
                return CallbackStatus.FAILED
        return CallbackStatus.CONNECTED

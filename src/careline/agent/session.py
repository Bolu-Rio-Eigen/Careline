from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging

from livekit import agents, rtc
from livekit.agents import AgentSession, ConversationItemAddedEvent, llm, room_io
from livekit.plugins import openai, silero
from livekit.plugins.openai.realtime import GPTLiveSession

from careline.agent.livekit_agent import CareLineAgent
from careline.agent.prompts import (
    BACKEND_INSTRUCTIONS,
    CALLBACK_BACKEND_INSTRUCTIONS,
    CALLBACK_FOR_SPOKEN,
    CALLBACK_UNNAMED_SPOKEN,
    SAVED_CALLER_SPOKEN,
    WELCOME_SPOKEN,
)
from careline.agent.state import CallState, ConversationPhase
from careline.agent.triage import triage_turn
from careline.config import Settings
from careline.schemas.commands import CreateCareEpisode
from careline.schemas.events import EpisodeActor, EpisodeActorType
from careline.services import build_services

logger = logging.getLogger(__name__)


async def run_voice_session(ctx: agents.JobContext, settings: Settings) -> None:
    """Run the full lifecycle of one CareLine conversation in a LiveKit SIP room.

    A job with empty metadata is a new inbound call. Read the call ID and
    number from the SIP participant, then use an HMAC-SHA-256 digest as the
    episode's lookup key. Keep the number in the active call state. It goes
    into the caller's saved profile if they give separate permission. When
    there is a named profile for that number, ask the person who answered to
    confirm their identity before using the profile to continue the call.

    A job with a callback request ID restores the episode and its destination.
    The greeting asks for the intended person. The agent gives that person
    the earlier episode context after confirmation and reuses the permission
    decision already recorded for the episode.

    The voice session runs the application services in the worker process.
    GPT-Live handles turns, and Silero provides speech detection for
    interruptions. Each caller message schedules a separate Decisions
    assessment using the running conversation. A failed assessment is
    logged and the last saved decision stays in place.

    On disconnect, cancel pending assessments, record the callback outcome
    or release any eligible callback, and close the resources for this job.

    Args:
        ctx: LiveKit job context for the room and SIP participant.
        settings: Validated process configuration for the models and services.
    """

    await ctx.connect()
    participant = await ctx.wait_for_participant(kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP)
    services = build_services(settings)
    actor = EpisodeActor(actor_type=EpisodeActorType.AGENT, actor_id="careline-agent")
    callback_request_id = ctx.job.metadata
    if callback_request_id == "":
        call_session_id = participant.attributes["sip.callID"]
        caller_phone_number = participant.attributes["sip.phoneNumber"]
        phone_digest = hmac.new(
            settings.caller_lookup_hmac_secret.get_secret_value().encode(),
            caller_phone_number.encode(),
            hashlib.sha256,
        ).hexdigest()
        logger.info(
            "call resolved", extra={"room": ctx.room.name, "call_session_id": call_session_id}
        )
        episode = await services.episodes.create(
            CreateCareEpisode(
                call_session_id=call_session_id, phone_lookup_key=f"hmac-sha256:{phone_digest}"
            ),
            actor=actor,
        )
        state = CallState(
            services=services,
            episode=episode,
            actor=actor,
            caller_phone_number=caller_phone_number,
        )
        greeting = WELCOME_SPOKEN
        profile = await services.profiles.find_saved_caller(state.episode_id)
        if profile is not None:
            if profile.display_name is not None:
                state.saved_caller = profile
                greeting = SAVED_CALLER_SPOKEN.format(name=profile.display_name)
        backend_instructions = BACKEND_INSTRUCTIONS
    else:
        callback = await services.callbacks.get_callback_request(callback_request_id)
        logger.info(
            "callback answered", extra={"room": ctx.room.name, "request_id": callback_request_id}
        )
        episode = await services.episodes.get(callback.episode_id)
        careline_user_id = episode.caller.careline_user_id
        assert careline_user_id is not None
        callback_for = await services.repository.get_profile(careline_user_id)
        assert callback_for is not None
        state = CallState(
            services=services,
            episode=episode,
            actor=actor,
            caller_phone_number=callback_for.primary_phone,
            phase=ConversationPhase.CALLBACK_CHECK,
        )
        accepted_destination_id = episode.coordination.accepted_destination_id
        if accepted_destination_id is not None:
            state.accepted_destination = await services.repository.get_accepted_destination(
                accepted_destination_id
            )
        greeting = CALLBACK_UNNAMED_SPOKEN
        if callback_for.display_name is not None:
            greeting = CALLBACK_FOR_SPOKEN.format(name=callback_for.display_name)
        backend_instructions = CALLBACK_BACKEND_INSTRUCTIONS

    session = AgentSession[CallState](
        userdata=state,
        llm=openai.realtime.GPTLiveModel(
            model=settings.careline_voice_model,
            voice=settings.careline_voice,
            api_key=settings.openai_api_key.get_secret_value(),
            responses_options={
                "model": settings.careline_backend_model,
                "instructions": backend_instructions,
                "text": {"verbosity": "low"},
                # Run tools in sequence so each one sees the preceding update to the episode.
                "parallel_tool_calls": False,
            },
        ),
        vad=silero.VAD.load(),
        max_tool_steps=settings.careline_max_tool_steps,
    )
    agent = CareLineAgent(state, greeting)
    triage_model = openai.DecisionModel(
        model=settings.careline_triage_model,
        api_key=settings.openai_api_key.get_secret_value(),
    )
    triage_tasks: set[asyncio.Task[object]] = set()

    def on_conversation_item_added(event: ConversationItemAddedEvent) -> None:
        """Schedule triage when a new conversation item is a caller message.

        Args:
            event: The new conversation item; only caller messages start a triage
        """

        item = event.item
        if not isinstance(item, llm.ChatMessage):
            return
        if item.role != "user":
            return
        voice = agent.duplex_session
        assert isinstance(voice, GPTLiveSession)
        task: asyncio.Task[object] = asyncio.create_task(
            triage_turn(state, triage_model, session.history, voice)
        )
        triage_tasks.add(task)
        task.add_done_callback(on_triage_done)

    def on_triage_done(task: asyncio.Task[object]) -> None:
        """Remove a finished triage task from the call and log any error it raised.

        Args:
            task: The task returned by the completed assessment
        """

        triage_tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error("triage failed", exc_info=error, extra={"room": ctx.room.name})

    def on_participant_disconnected(left: rtc.RemoteParticipant) -> None:
        """Shut down the job when the SIP participant for this call leaves the room.

        Args:
            left: The participant who left
        """

        if left.identity == participant.identity:
            ctx.shutdown(reason="caller hung up")

    async def end_call() -> None:
        """Cancel triage, record the callback outcome, and close the call resources."""

        # Cancel pending triage so it cannot update the episode after the call ends.
        pending = list(triage_tasks)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending)
        await triage_model.aclose()
        if callback_request_id == "":
            await services.callbacks.caller_hung_up(state.episode_id, actor=actor)
        else:
            await services.callbacks.callback_ended(
                callback_request_id, reached=state.returning_caller, actor=actor
            )
            if state.returning_caller:
                await services.callbacks.caller_hung_up(state.episode_id, actor=actor)
        await services.aclose()

    session.on("conversation_item_added", on_conversation_item_added)
    ctx.room.on("participant_disconnected", on_participant_disconnected)
    ctx.add_shutdown_callback(end_call)
    await session.start(
        room=ctx.room,
        agent=agent,
        room_options=room_io.RoomOptions(participant_identity=participant.identity),
    )

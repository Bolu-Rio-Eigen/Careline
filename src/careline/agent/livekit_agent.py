from __future__ import annotations

from typing import Annotated

from livekit.agents import Agent, RunContext, function_tool, llm
from livekit.plugins.openai.realtime import GPTLiveSession
from pydantic import Field

from careline.agent.facility_call import call_facility
from careline.agent.prompts import (
    CALLBACK_REACHED_SPOKEN,
    CALLBACK_SOMEONE_ELSE_SPOKEN,
    HANDOFF_DENIED_SPOKEN,
    HANDOFF_GRANTED_SPOKEN,
    NOT_SAVED_CALLER_SPOKEN,
    PERMISSION_DENIED_SPOKEN,
    VOICE_INSTRUCTIONS,
    WELCOME_BACK_SPOKEN,
)
from careline.agent.state import (
    CallState,
    ConversationPhase,
    PermissionDeclinedTool,
    StartupTool,
)
from careline.agent.tool_results import (
    Blocked,
    CallbackPerson,
    CallbackRecord,
    CallbackState,
    CallerDetails,
    CallProgress,
    CareNeedRecorded,
    DestinationAccepted,
    FacilityCandidates,
    FacilityConsulted,
    FacilityDetailsSms,
    FacilityOffer,
    HandoffPermission,
    LocationRecorded,
    NextAction,
    NextFacility,
    SavedCaller,
)
from careline.schemas.care import CareCapability
from careline.schemas.commands import (
    AcceptChosenDestination,
    CancelCallback,
    ConfirmCallerIdentity,
    GrantPermission,
    RecordCareNeed,
    RecordEpisodeLocation,
    RecordFacilityResponse,
    RequestCallback,
    SaveCallerDetails,
)
from careline.schemas.coordination import CoordinationAction
from careline.schemas.episode import FacilityResponse
from careline.schemas.permissions import PermissionDecision, PermissionPurpose
from careline.schemas.routing import FacilityRecord, RouteEstimate

FACILITY_OFFER_COUNT = 3


class CareLineAgent(Agent):
    """Run CareLine's side of the current phone conversation and expose its coordination tools."""

    def __init__(self, state: CallState, greeting: str) -> None:
        """Build the agent using the call's state, greeting, and facility registry.

        Args:
            state: The call's state, shared with the LiveKit session as userdata
            greeting: The opening line: the welcome, the question asking for the
                person who saved this number, or the callback greeting
        """

        self._greeting = greeting
        self._facilities: dict[str, FacilityRecord] = {}
        for facility in state.services.facilities:
            self._facilities[facility.facility_id] = facility
        super().__init__(instructions=VOICE_INSTRUCTIONS)
        self._all_tools: tuple[llm.Tool | llm.Toolset, ...] = tuple(self.tools)

    async def _refresh_tools(self, state: CallState) -> None:
        """Reload the episode and publish the tools that are available in its current phase.

        GPT-Live cannot change instructions during a call, but it can change
        the tools, so the phase reaches the model through its tool set.

        Args:
            state: The call state to rebuild from
        """

        state.episode = await state.services.episodes.get(state.episode_id)
        names: set[str] = set()
        if state.phase is ConversationPhase.PERMISSION:
            names.add(StartupTool.RECORD_CURRENT_SESSION_PERMISSION)
        elif state.phase is ConversationPhase.CALLBACK_CHECK:
            names.add(StartupTool.CONFIRM_CALLBACK_PERSON)
        elif state.phase is ConversationPhase.PERMISSION_DECLINED:
            names.update(PermissionDeclinedTool)
        else:
            for tool in self._all_tools:
                names.add(tool.id)
            names.difference_update(StartupTool)
        if state.saved_caller is not None:
            if state.phase is not ConversationPhase.PERMISSION_DECLINED:
                names.add(StartupTool.CONFIRM_SAVED_CALLER)
        tools: list[llm.Tool | llm.Toolset] = []
        for tool in self._all_tools:
            if tool.id in names:
                tools.append(tool)
        await self.update_tools(tools)

    async def _record_permission(
        self,
        context: RunContext[CallState],
        purpose: PermissionPurpose,
        consented: bool,
    ) -> None:
        """Save the caller's permission decision with the ID of the tool call that recorded it.

        Args:
            context: The tool call, whose id names the decision
            purpose: What the caller was asked
            consented: True for a yes, false for a no
        """

        state = context.userdata
        decision = PermissionDecision.DENIED
        if consented:
            decision = PermissionDecision.GRANTED
        await state.services.episodes.record_permission(
            GrantPermission(
                episode_id=state.episode_id,
                purpose=purpose,
                decision=decision,
                event_id=context.function_call.call_id,
            ),
            actor=state.actor,
        )

    def _offer(self, estimate: RouteEstimate) -> FacilityOffer:
        """Turn a ranked directory result into a facility offer the voice model can read aloud.

        Args:
            estimate: The facility and how far it is from the caller
        """

        facility = self._facilities[estimate.facility_id]
        offer = FacilityOffer(
            facility_id=facility.facility_id, name=facility.name, address=facility.address
        )
        if estimate.distance_meters is not None:
            offer.distance_km = round(estimate.distance_meters / 1000, 1)
        if estimate.eta_seconds is not None:
            offer.travel_minutes = max(1, round(estimate.eta_seconds / 60))
        return offer

    async def on_enter(self) -> None:
        """Load the allowed tools before asking the voice model to say the opening line.

        GPT-Live has no text-to-speech for exact wording, so the greeting is
        given to the model as something to say in its own voice.
        """

        await self._refresh_tools(self.session.userdata)
        duplex_session = self.duplex_session
        assert isinstance(duplex_session, GPTLiveSession)
        duplex_session.append_commentary(f'Greet the caller with exactly: "{self._greeting}"')

    @function_tool()
    async def record_current_session_permission(
        self,
        context: RunContext[CallState],
        consented: bool,
    ) -> str:
        """Save permission for the current call after the caller consents or clearly asks for help.

        Use a clear request for care after the opening as permission for this
        call. Wait for a clear answer when the input is silence, noise, or
        unclear speech. Ask for disclosure, profile storage, and messaging
        permissions separately when the call reaches those steps.

        Args:
            consented: True for an affirmative answer or a clear request for
                care, and False for an explicit refusal.
        """

        state = context.userdata
        await self._record_permission(context, PermissionPurpose.CURRENT_SESSION, consented)
        if not consented:
            state.phase = ConversationPhase.PERMISSION_DECLINED
            await self._refresh_tools(state)
            return CallProgress(
                phase=state.phase,
                returning_caller=state.returning_caller,
                spoken_response=PERMISSION_DENIED_SPOKEN,
            ).model_dump_json(exclude_none=True)
        state.phase = ConversationPhase.NARRATIVE
        readiness = await state.services.coordination_readiness.evaluate(state.episode_id)
        await self._refresh_tools(state)
        return CallProgress(
            phase=state.phase,
            returning_caller=state.returning_caller,
            next_action=readiness.action,
        ).model_dump_json(exclude_none=True)

    @function_tool()
    async def confirm_saved_caller(
        self,
        context: RunContext[CallState],
        is_them: bool,
    ) -> str:
        """Confirm whether the person speaking is the person saved against this phone number.

        The greeting asks for the named person because multiple people can use
        the same phone. Call this after a clear yes or no. Rephrase the question
        if the answer is unclear. Use the profile on confirmation. On refusal,
        continue with this caller as a new person and leave the profile unlinked.

        Args:
            is_them: True when the caller confirms they are the named person and
                False when they explicitly say they are someone else.
        """

        state = context.userdata
        profile = state.saved_caller
        assert profile is not None
        state.saved_caller = None
        if not is_them:
            await self._refresh_tools(state)
            return SavedCaller(
                confirmed=False, spoken_response=NOT_SAVED_CALLER_SPOKEN
            ).model_dump_json()
        await state.services.episodes.confirm_caller_identity(
            ConfirmCallerIdentity(
                episode_id=state.episode_id, careline_user_id=profile.careline_user_id
            ),
            actor=state.actor,
        )
        state.returning_caller = True
        await self._refresh_tools(state)
        return SavedCaller(
            confirmed=True,
            spoken_response=WELCOME_BACK_SPOKEN.format(name=profile.display_name),
        ).model_dump_json()

    @function_tool()
    async def confirm_callback_person(
        self,
        context: RunContext[CallState],
        is_them: bool,
    ) -> str:
        """Confirm that the intended recipient is on the line before continuing the earlier episode.

        Use the answer to the callback greeting to check the person on the line.
        Call again if someone else hands the phone to the intended recipient.
        The tool returns the earlier episode summary after confirmation. Keep
        the previous conversation private while speaking to anyone else.

        Args:
            is_them: True when the intended person confirms their identity and
                False when the person speaking says they are someone else.
        """

        state = context.userdata
        if not is_them:
            return CallbackPerson(
                confirmed=False, spoken_response=CALLBACK_SOMEONE_ELSE_SPOKEN
            ).model_dump_json(exclude_none=True)
        state.phase = ConversationPhase.NARRATIVE
        state.returning_caller = True
        await self._refresh_tools(state)
        episode = state.episode
        care_need = None
        if episode.care_goal is not None:
            care_need = episode.care_goal.free_text_summary
        triage_urgent = None
        if episode.triage is not None:
            triage_urgent = episode.triage.urgent
        accepted_facility = None
        if state.accepted_destination is not None:
            accepted_facility = self._facilities[state.accepted_destination.facility_id].name
        readiness = await state.services.coordination_readiness.evaluate(state.episode_id)
        return CallbackPerson(
            confirmed=True,
            where_things_stopped=CallbackRecord(
                care_need=care_need,
                triage_urgent=triage_urgent,
                location=episode.location.spoken_area,
                accepted_facility=accepted_facility,
                next_action=readiness.action,
            ),
            spoken_response=CALLBACK_REACHED_SPOKEN,
        ).model_dump_json(exclude_none=True)

    @function_tool()
    async def record_care_need(
        self,
        context: RunContext[CallState],
        summary: Annotated[str, Field(min_length=1, max_length=600)],
        required_capability: CareCapability,
    ) -> str:
        """Save the caller's description of the care they need and the matching capability.

        The facility can hear this summary if the caller later allows disclosure.
        Use the problem, timing, pregnancy weeks or child's age, and uncertainty
        as the caller described them. Ask about unclear words before using them
        as symptoms. Save an updated summary when the caller adds or corrects
        information. Use one of the configured capability codes. An urgent
        episode rejects routine antenatal registration, so use the appropriate
        urgent maternity or paediatric capability for that episode.

        Args:
            summary: The caller's account of the care they need.
            required_capability: Capability code used to filter the facility registry.
        """

        state = context.userdata
        await state.services.episodes.record_care_need(
            RecordCareNeed(
                episode_id=state.episode_id,
                free_text_summary=summary,
                capability=required_capability,
            ),
            actor=state.actor,
        )
        state.offered_facility_ids = []
        state.ranked_facilities = None
        await self._refresh_tools(state)
        if state.episode.coordination.accepted_destination_id is None:
            state.accepted_destination = None
        triage_urgent = False
        if state.episode.triage is not None:
            triage_urgent = state.episode.triage.urgent
        readiness = await state.services.coordination_readiness.evaluate(state.episode_id)
        return CareNeedRecorded(
            triage_urgent=triage_urgent, next_action=readiness.action
        ).model_dump_json(exclude_none=True)

    @function_tool()
    async def record_spoken_location(
        self,
        context: RunContext[CallState],
        spoken_area: Annotated[str, Field(min_length=1, max_length=200)],
        landmark: Annotated[str | None, Field(max_length=200)] = None,
    ) -> str:
        """Save the area the caller said aloud, with their landmark when they gave one.

        Ask the caller for their current area and an optional nearby landmark.
        Use the place they actually said. Ask them to repeat unclear speech and
        avoid substituting locations from directory results or model knowledge.
        The caller can do this entirely over the phone without GPS, a map link,
        mobile data, or WhatsApp.

        Args:
            spoken_area: The area the caller gives in their own words.
            landmark: A nearby place the caller names that helps resolve the area.
        """

        state = context.userdata
        await state.services.episodes.record_location(
            RecordEpisodeLocation(
                episode_id=state.episode_id,
                spoken_area=spoken_area,
                landmark=landmark,
            ),
            actor=state.actor,
        )
        state.offered_facility_ids = []
        state.ranked_facilities = None
        await self._refresh_tools(state)
        return LocationRecorded(spoken_area=spoken_area, landmark=landmark).model_dump_json(
            exclude_none=True
        )

    @function_tool()
    async def consult_accepted_facility(self, context: RunContext[CallState]) -> str:
        """Call the facility the caller chose and check whether its staff can receive them.

        Call when next_action is consult_facility. The caller stays on this call
        while CareLine phones the facility separately. It first asks, without
        saying who the caller is, whether the facility can receive them. Only if
        it says yes, and the caller agreed to share, does CareLine tell it the
        caller's details on the same call. The facility is never joined to the
        caller's call.
        """

        state = context.userdata
        readiness = await state.services.coordination_readiness.evaluate(state.episode_id)
        if readiness.action is not CoordinationAction.CONSULT_FACILITY:
            return Blocked(
                next_action=readiness.action,
                missing_prerequisites=list(readiness.missing_prerequisites),
            ).model_dump_json(exclude_none=True)
        accepted = state.accepted_destination
        episode = state.episode
        care_goal = episode.care_goal
        assert accepted is not None
        assert care_goal is not None
        caller_details = None
        if episode.permissions.allows(PermissionPurpose.HANDOFF_DISCLOSURE):
            notes: list[str] = []
            if state.handoff_name is not None:
                notes.append(f"- Name: {state.handoff_name}")
            notes.append(f"- What is happening: {care_goal.free_text_summary}")
            if state.ranked_facilities is not None:
                for estimate in state.ranked_facilities:
                    if estimate.facility_id != accepted.facility_id:
                        continue
                    if estimate.eta_seconds is not None:
                        minutes = max(1, round(estimate.eta_seconds / 60))
                        notes.append(f"- Travel time to you by road: about {minutes} minutes")
            caller_details = "\n".join(notes)
        facility_call = await call_facility(
            state.services.settings,
            self._facilities[accepted.facility_id],
            care_goal,
            caller_details,
        )
        await state.services.coordination.record_facility_response(
            RecordFacilityResponse(
                episode_id=state.episode_id,
                accepted_destination_id=accepted.accepted_destination_id,
                response=facility_call.response,
            ),
            actor=state.actor,
        )
        details_shared = False
        if facility_call.response is FacilityResponse.CAN_RECEIVE:
            if facility_call.details_shared:
                assert caller_details is not None
                await state.services.coordination.record_handoff(
                    state.episode_id, caller_details, actor=state.actor
                )
                details_shared = True
        next_step = await state.services.coordination_readiness.evaluate(state.episode_id)
        await self._refresh_tools(state)
        return FacilityConsulted(
            facility_id=accepted.facility_id,
            facility_response=facility_call.response,
            facility_said=facility_call.summary,
            details_shared=details_shared,
            next_action=next_step.action,
            missing_prerequisites=list(next_step.missing_prerequisites),
        ).model_dump_json(exclude_none=True)

    @function_tool()
    async def save_caller_details(
        self,
        context: RunContext[CallState],
        consented: bool,
        name: str | None = None,
    ) -> str:
        """Record the caller's decision about keeping their phone number and optional name.

        Ask once for permission to keep the number from the current SIP call
        for future recognition and callbacks. Ask what name to use when greeting
        them. Save the profile on an affirmative answer, creating it when needed.
        A refusal leaves the profile unchanged. The number already comes from
        telephony, so there is no need to ask the caller to read it out.

        Args:
            consented: True for agreement and False for refusal.
            name: The name the caller gave during this call, when supplied.
        """

        state = context.userdata
        await self._record_permission(context, PermissionPurpose.PROFILE_PERSISTENCE, consented)
        if not consented:
            await self._refresh_tools(state)
            return CallerDetails(saved=False).model_dump_json()
        assert state.caller_phone_number is not None
        await state.services.profiles.save_caller_details(
            SaveCallerDetails(
                episode_id=state.episode_id, phone_number=state.caller_phone_number, name=name
            ),
            actor=state.actor,
        )
        await self._refresh_tools(state)
        return CallerDetails(saved=True).model_dump_json()

    @function_tool()
    async def request_callback(self, context: RunContext[CallState]) -> str:
        """Queue a return call for after the current call ends.

        Use this after the caller asks for a return call. The job dials the saved
        profile number once this call ends so the agent can continue this episode.
        If there is no saved number, ask permission to use the current SIP number,
        run save_caller_details, and retry after the profile is saved.
        """

        state = context.userdata
        request = await state.services.callbacks.request_callback(
            RequestCallback(
                episode_id=state.episode_id, idempotency_key=context.function_call.call_id
            ),
            actor=state.actor,
        )
        await self._refresh_tools(state)
        return CallbackState(request_id=request.request_id, status=request.status).model_dump_json(
            exclude_none=True
        )

    @function_tool()
    async def cancel_callback(
        self,
        context: RunContext[CallState],
        request_id: str,
    ) -> str:
        """Cancel the callback request the caller has asked to withdraw.

        Call only when the caller asks to cancel it. Returns the callback's new
        status.

        Args:
            request_id: Request id returned by request_callback
        """

        state = context.userdata
        request = await state.services.callbacks.cancel_callback(
            CancelCallback(episode_id=state.episode_id, request_id=request_id),
            actor=state.actor,
        )
        await self._refresh_tools(state)
        return CallbackState(request_id=request.request_id, status=request.status).model_dump_json(
            exclude_none=True
        )

    @function_tool()
    async def read_next_coordination_action(self, context: RunContext[CallState]) -> str:
        """Read the next coordination action for the current episode.

        Call when you are unsure what to do next, or after a step whose result
        gave no next_action. Returns next_action and anything still missing in
        missing_prerequisites.
        """

        state = context.userdata
        readiness = await state.services.coordination_readiness.evaluate(state.episode_id)
        return NextAction(
            action=readiness.action,
            missing_prerequisites=list(readiness.missing_prerequisites),
        ).model_dump_json(exclude_none=True)

    @function_tool()
    async def find_facility_candidates(self, context: RunContext[CallState]) -> str:
        """Return up to three directory matches for the caller's care need and location.

        Use this after saving the care need and location. The results come from
        the directory in ranked order. A separate phone call checks whether the
        facility the caller chooses can accept them at that time.
        """

        state = context.userdata
        readiness = await state.services.coordination_readiness.evaluate(state.episode_id)
        if readiness.action in (
            CoordinationAction.COLLECT_CARE_GOAL,
            CoordinationAction.COLLECT_LOCATION,
        ):
            return Blocked(
                next_action=readiness.action,
                missing_prerequisites=list(readiness.missing_prerequisites),
            ).model_dump_json(exclude_none=True)
        ranked = await state.services.routing.rank(state.episode_id)
        state.ranked_facilities = ranked
        offers: list[FacilityOffer] = []
        for estimate in ranked[:FACILITY_OFFER_COUNT]:
            offers.append(self._offer(estimate))
            if estimate.facility_id not in state.offered_facility_ids:
                state.offered_facility_ids.append(estimate.facility_id)
        await self._refresh_tools(state)
        return FacilityCandidates(offers=offers).model_dump_json(exclude_none=True)

    @function_tool()
    async def progress_to_next_facility(self, context: RunContext[CallState]) -> str:
        """Pick the next ranked facility that this caller has yet to hear about or choose.

        Call when next_action is choose_another_facility and the caller wants a
        facility you have not already offered, or when the caller turns down
        every facility you offered. Returns the next facility to offer by name
        and address in next_offer, or exhausted when none is left.
        """

        state = context.userdata
        if state.ranked_facilities is None:
            state.ranked_facilities = await state.services.routing.rank(state.episode_id)
        estimate = await state.services.routing.next_facility(
            state.episode_id, state.ranked_facilities, state.offered_facility_ids
        )
        if estimate is None:
            return NextFacility(exhausted=True).model_dump_json(exclude_none=True)
        state.offered_facility_ids.append(estimate.facility_id)
        return NextFacility(next_offer=self._offer(estimate), exhausted=False).model_dump_json(
            exclude_none=True
        )

    @function_tool()
    async def record_destination_confirmation(
        self,
        context: RunContext[CallState],
        facility_id: str,
    ) -> str:
        """Save the exact offered facility the caller explicitly chose.

        Call only in response to the caller choosing this exact offered
        facility.

        Args:
            facility_id: The facility id from find_facility_candidates or
                progress_to_next_facility
        """

        state = context.userdata
        if facility_id not in state.offered_facility_ids:
            return Blocked(missing_prerequisites=["facility_offered_on_this_call"]).model_dump_json(
                exclude_none=True
            )
        destination = await state.services.coordination.accept_destination(
            AcceptChosenDestination(
                episode_id=state.episode_id,
                facility_id=facility_id,
                source_turn_id=context.function_call.call_id,
            ),
            actor=state.actor,
        )
        state.accepted_destination = destination
        readiness = await state.services.coordination_readiness.evaluate(state.episode_id)
        facility = self._facilities[destination.facility_id]
        await self._refresh_tools(state)
        return DestinationAccepted(
            facility_id=destination.facility_id,
            name=facility.name,
            address=facility.address,
            next_action=readiness.action,
            missing_prerequisites=list(readiness.missing_prerequisites),
        ).model_dump_json(exclude_none=True)

    @function_tool()
    async def send_accepted_facility_details(
        self,
        context: RunContext[CallState],
        consented: bool,
    ) -> str:
        """Record the caller's SMS permission and queue the selected facility's written details.

        The text goes to the phone this call is on and holds the hospital's
        name, address and a nearby landmark. Call only after asking whether
        CareLine may send the accepted hospital's written details to the
        caller's phone.

        Args:
            consented: True after permission to send the text and False after refusal
        """

        state = context.userdata
        await self._record_permission(context, PermissionPurpose.FUTURE_COMMUNICATIONS, consented)
        if not consented:
            await self._refresh_tools(state)
            return FacilityDetailsSms(status="not_requested").model_dump_json(exclude_none=True)
        assert state.caller_phone_number is not None
        message = await state.services.facility_details.request(
            state.episode_id,
            phone_number=state.caller_phone_number,
            idempotency_key=context.function_call.call_id,
        )
        await self._refresh_tools(state)
        sms = FacilityDetailsSms(message_id=message.message_id, status=message.status)
        return sms.model_dump_json(exclude_none=True)

    @function_tool()
    async def read_facility_details_delivery(
        self,
        context: RunContext[CallState],
        message_id: str,
    ) -> str:
        """Look up the status of the selected facility's SMS before reporting it to the caller.

        Check this before telling the caller the text was sent. Report it as
        sent only when the outbox status is `delivered`.

        Args:
            message_id: The ID returned by send_accepted_facility_details.
        """

        state = context.userdata
        message = await state.services.facility_details.status(state.episode_id, message_id)
        sms = FacilityDetailsSms(message_id=message.message_id, status=message.status)
        return sms.model_dump_json(exclude_none=True)

    @function_tool()
    async def record_handoff_disclosure_permission(
        self,
        context: RunContext[CallState],
        consented: bool,
        name: Annotated[str | None, Field(max_length=160)] = None,
    ) -> str:
        """Save the caller's separate decision about giving their details to the selected facility.

        Ask whether CareLine may share the caller's name and account with the
        chosen facility once it confirms it can receive them. Use this tool only
        after an explicit answer in the caller's own words. A destination choice
        does not grant handoff permission. The facility can still be asked about
        availability when the caller declines disclosure.

        Args:
            consented: True after explicit agreement and False after explicit refusal.
            name: The name the caller asks the facility to expect. Omit it when
                they have given no name.
        """

        state = context.userdata
        await self._record_permission(context, PermissionPurpose.HANDOFF_DISCLOSURE, consented)
        spoken = HANDOFF_DENIED_SPOKEN
        state.handoff_name = None
        if consented:
            spoken = HANDOFF_GRANTED_SPOKEN
            state.handoff_name = name
        await self._refresh_tools(state)
        return HandoffPermission(granted=consented, spoken_response=spoken).model_dump_json(
            exclude_none=True
        )

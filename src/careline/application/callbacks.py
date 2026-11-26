from __future__ import annotations

import logging
from datetime import timedelta

from careline.application.audit import audit_event
from careline.application.coordination_readiness import CoordinationReadinessService
from careline.application.errors import ConflictError, NotFoundError, SafetyGateError
from careline.application.policy import PolicyEnforcer
from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.system import Clock, IdFactory
from careline.ports.telephony import CallbackDialer
from careline.schemas.callback import CallbackRequest, CallbackStatus
from careline.schemas.commands import CancelCallback, RequestCallback
from careline.schemas.coordination import CoordinationAction
from careline.schemas.episode import CareEpisode, IdentityStatus
from careline.schemas.events import EpisodeActor, EpisodeActorType, EpisodeEventDraft
from careline.schemas.permissions import PermissionPurpose
from careline.schemas.policy import CareAction, PolicyContext

logger = logging.getLogger(__name__)

DIALER = EpisodeActor(actor_type=EpisodeActorType.SYSTEM, actor_id="callback-dialer")


class CallbackService:
    """Manage callback requests from the caller's first request through dialing and completion."""

    def __init__(
        self,
        repository: SQLAlchemyCoordinationRepository,
        readiness: CoordinationReadinessService,
        dialer: CallbackDialer,
        policy: PolicyEnforcer,
        clock: Clock,
        ids: IdFactory,
        *,
        batch_size: int,
        max_dials: int,
        retry_after: timedelta,
    ) -> None:
        """Configure callback storage, the telephony provider, and the dispatch and retry limits.

        Args:
            repository: Storage for episodes, saved phone numbers and callback requests
            readiness: Says whether care was still being arranged
            dialer: Places the callback calls
            policy: Checks the caller's permission
            clock: Source of the current time
            ids: Generator for callback and audit event ids
            batch_size: Most callbacks dialled per run
            max_dials: Most times one callback is dialled before CareLine gives up
            retry_after: How long after an unanswered or failed dial to try again
        """

        self._repository = repository
        self._readiness = readiness
        self._dialer = dialer
        self._policy = policy
        self._clock = clock
        self._ids = ids
        self._batch_size = batch_size
        self._max_dials = max_dials
        self._retry_after = retry_after

    async def request_callback(
        self, command: RequestCallback, *, actor: EpisodeActor
    ) -> CallbackRequest:
        """Hold a caller-requested callback until the active conversation ends.

        Args:
            command: The episode and the request's idempotency key
            actor: Who asked

        Raises:
            SafetyGateError: If the caller is not confirmed or has no saved phone number
        """

        episode = await self._repository.get_episode(command.episode_id)
        await self._policy.require(
            CareAction.REQUEST_CALLBACK, PolicyContext(episode=episode, actor=actor)
        )
        phone_number = await self._caller_phone_number(episode)
        if phone_number is None:
            raise SafetyGateError("a callback needs a confirmed caller with a saved phone number")
        return await self._create(episode, CallbackStatus.REQUESTED, command.idempotency_key, actor)

    async def caller_hung_up(self, episode_id: str, *, actor: EpisodeActor) -> None:
        """Release waiting callbacks and schedule recovery for an eligible dropped call.

        A callback is added automatically, once per episode, when the caller
        hung up with care still being arranged, has no callback already
        coming (a retry still to be tried counts as coming), and can be called
        back.

        Args:
            episode_id: The episode whose caller hung up
            actor: The agent that saw the caller hang up
        """

        callback_coming = False
        for request in await self._repository.list_episode_callback_requests(episode_id):
            if request.status is CallbackStatus.REQUESTED:
                queued = request.transition(CallbackStatus.QUEUED, at=self._clock.now())
                await self._repository.save_callback_progress(
                    request, queued, self._event(queued, actor)
                )
                callback_coming = True
            if request.status in (
                CallbackStatus.QUEUED,
                CallbackStatus.DIALING,
                CallbackStatus.CONNECTED,
            ):
                callback_coming = True
            if request.status in (CallbackStatus.NO_ANSWER, CallbackStatus.FAILED):
                if request.dial_count < self._max_dials:
                    callback_coming = True
        if callback_coming:
            return
        key = f"dropped-call:{episode_id}"
        if await self._repository.get_callback_request_for_command(episode_id, key) is not None:
            return
        episode = await self._repository.get_episode(episode_id)
        if episode.care_goal is None:
            return
        if not episode.permissions.allows(PermissionPurpose.CURRENT_SESSION):
            return
        if await self._caller_phone_number(episode) is None:
            return
        readiness = await self._readiness.evaluate(episode_id)
        if readiness.action in (
            CoordinationAction.HANDOFF_DELIVERED,
            CoordinationAction.COMPLETE_WITHOUT_REFERRAL,
        ):
            return
        await self._create(episode, CallbackStatus.QUEUED, key, actor)

    async def callback_ended(self, request_id: str, *, reached: bool, actor: EpisodeActor) -> None:
        """Save whether an answered callback reached its intended recipient.

        It is completed when the person it was for came to the phone, and
        unanswered otherwise, so staff can dial it again.

        Args:
            request_id: The callback whose call ended
            reached: Whether the person the callback was for said it was them
            actor: The agent that was on the call
        """

        request = await self._repository.get_callback_request(request_id)
        assert request is not None
        outcome = CallbackStatus.NO_ANSWER
        if reached:
            outcome = CallbackStatus.COMPLETED
        ended = request.transition(outcome, at=self._clock.now())
        await self._repository.save_callback_progress(request, ended, self._event(ended, actor))

    async def cancel_callback(
        self, command: CancelCallback, *, actor: EpisodeActor
    ) -> CallbackRequest:
        """Cancel a pending callback while it is still eligible for cancellation.

        Args:
            command: The episode and the callback to cancel
            actor: Who cancelled it

        Raises:
            ConflictError: If the callback is already being dialled or is finished
        """

        request = await self.get_callback_request(command.request_id)
        if request.episode_id != command.episode_id:
            raise NotFoundError(f"callback request {command.request_id!r} does not exist")
        if request.status not in (CallbackStatus.REQUESTED, CallbackStatus.QUEUED):
            raise ConflictError("a callback can only be cancelled before it is dialled")
        cancelled = request.transition(CallbackStatus.CANCELLED, at=self._clock.now())
        await self._repository.save_callback_progress(
            request, cancelled, self._event(cancelled, actor)
        )
        return cancelled

    async def get_callback_request(self, request_id: str) -> CallbackRequest:
        """Load the callback request associated with the supplied ID.

        Args:
            request_id: The callback to read

        Raises:
            NotFoundError: If there is no such callback
        """

        request = await self._repository.get_callback_request(request_id)
        if request is None:
            raise NotFoundError(f"callback request {request_id!r} does not exist")
        return request

    async def dispatch_due(self) -> int:
        """Release callbacks due for retry and place queued calls in creation order.

        First, move eligible unanswered or failed requests back to QUEUED.
        Before placing a call, persist DIALING with the new attempt number
        and room name. That state change is how workers claim the attempt.
        Persist the outcome returned by LiveKit when the dial completes.

        Returns:
            How many callbacks were dialled
        """

        retries = await self._repository.list_callbacks_to_retry(
            self._clock.now() - self._retry_after, self._max_dials, limit=self._batch_size
        )
        for request in retries:
            queued_again = request.transition(CallbackStatus.QUEUED, at=self._clock.now())
            await self._repository.save_callback_progress(
                request, queued_again, self._event(queued_again, DIALER)
            )
        queued = await self._repository.list_callback_requests_by_status(
            CallbackStatus.QUEUED, limit=self._batch_size
        )
        for request in queued:
            dial_count = request.dial_count + 1
            room_name = f"{request.request_id}-{dial_count}"
            dialing = request.transition(CallbackStatus.DIALING, at=self._clock.now()).model_copy(
                update={"dial_count": dial_count, "room_name": room_name}
            )
            await self._repository.save_callback_progress(
                request, dialing, self._event(dialing, DIALER)
            )
            episode = await self._repository.get_episode(request.episode_id)
            phone_number = await self._caller_phone_number(episode)
            assert phone_number is not None
            try:
                outcome = await self._dialer.dial(room_name, phone_number, request.request_id)
            except Exception:  # noqa: BLE001 - provider errors end this dial attempt
                logger.exception("callback dial failed", extra={"request_id": request.request_id})
                outcome = CallbackStatus.FAILED
            finished = dialing.transition(outcome, at=self._clock.now())
            await self._repository.save_callback_progress(
                dialing, finished, self._event(finished, DIALER)
            )
        return len(queued)

    async def _create(
        self,
        episode: CareEpisode,
        status: CallbackStatus,
        idempotency_key: str,
        actor: EpisodeActor,
    ) -> CallbackRequest:
        """Build and persist a callback tied to the current episode.

        Args:
            episode: The episode the callback carries on
            status: REQUESTED while the caller is on the line, QUEUED once they hung up
            idempotency_key: The key the callback is found by again
            actor: Who asked for it
        """

        now = self._clock.now()
        grants = episode.permissions.grants
        request = CallbackRequest(
            request_id=self._ids.new("callback-request"),
            episode_id=episode.episode_id,
            permission_event_id=grants[PermissionPurpose.CURRENT_SESSION].event_id,
            status=status,
            dial_count=0,
            room_name=None,
            created_at=now,
            updated_at=now,
        )
        await self._repository.create_callback_request(
            request, self._event(request, actor), idempotency_key
        )
        return request

    async def _caller_phone_number(self, episode: CareEpisode) -> str | None:
        """Resolve the confirmed profile's primary saved contact for outbound dialing.

        Args:
            episode: The caller's episode

        Returns:
            None when the caller is not confirmed or has no saved phone number
        """

        caller = episode.caller
        if caller.identity_status is not IdentityStatus.CONFIRMED:
            return None
        assert caller.careline_user_id is not None
        profile = await self._repository.get_profile(caller.careline_user_id)
        if profile is None:
            return None
        return profile.primary_phone

    def _event(self, request: CallbackRequest, actor: EpisodeActor) -> EpisodeEventDraft:
        """Create the timeline event for a change in a callback's status.

        Args:
            request: The callback in its new status
            actor: Who changed it
        """

        return audit_event(
            ids=self._ids,
            clock=self._clock,
            episode_id=request.episode_id,
            event_type=request.status.episode_event,
            actor=actor,
            payload={
                "request_id": request.request_id,
                "status": request.status.value,
                "dial_count": request.dial_count,
            },
        )

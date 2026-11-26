from __future__ import annotations

from careline.application.audit import audit_event
from careline.application.errors import SafetyGateError
from careline.domain.authorization import policy_denial
from careline.infrastructure.repository import SQLAlchemyCoordinationRepository
from careline.ports.system import Clock, IdFactory
from careline.schemas.events import EpisodeEventType
from careline.schemas.policy import CareAction, PolicyContext


class PolicyEnforcer:
    """Check policy before an action and record an audit event when the action is refused."""

    def __init__(
        self,
        repository: SQLAlchemyCoordinationRepository,
        clock: Clock,
        ids: IdFactory,
    ) -> None:
        """Use the episode repository to persist the reasons for refused actions.

        Args:
            repository: Storage for the refusal event
            clock: Source of the current time
            ids: Generator for event ids
        """

        self._repository = repository
        self._clock = clock
        self._ids = ids

    async def require(self, action: CareAction, context: PolicyContext) -> None:
        """Check the requested action and raise a safety error after recording a refusal.

        Args:
            action: What CareLine is about to do
            context: The episode and who is acting
        """

        denial = policy_denial(action, context)
        if denial is None:
            return
        await self._repository.append_episode_event(
            audit_event(
                ids=self._ids,
                clock=self._clock,
                episode_id=context.episode.episode_id,
                event_type=EpisodeEventType.POLICY_DENIED,
                actor=context.actor,
                payload={
                    "action": action.value,
                    "denial_code": denial.code.value,
                    "reason": denial.reason,
                },
            )
        )
        raise SafetyGateError(denial.reason)

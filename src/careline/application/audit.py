from pydantic import JsonValue

from careline.ports.system import Clock, IdFactory
from careline.schemas.events import EpisodeActor, EpisodeEventDraft, EpisodeEventType


def audit_event(
    *,
    ids: IdFactory,
    clock: Clock,
    episode_id: str,
    event_type: EpisodeEventType,
    actor: EpisodeActor,
    payload: dict[str, JsonValue],
    command_id: str | None = None,
) -> EpisodeEventDraft:
    """Create an episode event with a generated ID and the current time from the injected clock.

    Args:
        ids: Source of the event id
        clock: Source of the time
        episode_id: The episode the event belongs to
        event_type: What happened
        actor: Who did it
        payload: The event's details
        command_id: The request the event came from, if any
    """

    return EpisodeEventDraft(
        event_id=ids.new("event"),
        episode_id=episode_id,
        event_type=event_type,
        actor=actor,
        payload=payload,
        occurred_at=clock.now(),
        command_id=command_id,
    )

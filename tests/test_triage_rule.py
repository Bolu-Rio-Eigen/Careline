from __future__ import annotations

from datetime import UTC, datetime

import pytest

from careline.domain.triage import is_urgent
from careline.schemas.commands import RecordTriage
from careline.schemas.episode import Triage


def reading(urgent: float) -> RecordTriage:
    """Construct the urgency and uncertainty readings supplied by the Decisions model.

    Args:
        urgent: Probability the call is urgent
    """

    return RecordTriage(episode_id="episode", urgent_probability=urgent, unclear_probability=0.0)


def earlier(urgent: bool) -> Triage:
    """Create an earlier assessment to test how the rule carries urgency forward.

    Args:
        urgent: Whether the earlier triage judged the call urgent
    """

    return Triage(
        urgent=urgent,
        urgent_probability=0.5,
        unclear_probability=0.1,
        assessed_at=datetime.now(UTC),
    )


@pytest.mark.parametrize(
    ("urgent", "expected"),
    [(0.2, True), (0.9, True), (0.19, False), (0.0, False)],
    ids=["at the threshold", "clearly urgent", "just below", "nothing urgent"],
)
def test_urgent_from_probability(urgent: float, expected: bool) -> None:
    assert is_urgent(reading(urgent), None) is expected


def test_urgency_is_never_lowered() -> None:
    assert is_urgent(reading(0.0), earlier(True)) is True


def test_not_urgent_before_can_become_urgent() -> None:
    assert is_urgent(reading(0.6), earlier(False)) is True

from __future__ import annotations

from careline.schemas.commands import RecordTriage
from careline.schemas.episode import Triage

# The rule is tuned to flag possible urgency early and to keep that decision for the episode.
# Treat both thresholds as provisional until they are calibrated on labelled calls.
URGENT_THRESHOLD = 0.2
UNCLEAR_THRESHOLD = 0.5


def is_urgent(reading: RecordTriage, previous: Triage | None) -> bool:
    """Apply the urgency threshold while retaining an earlier urgent assessment.

    Args:
        reading: The Decisions model's probabilities for the call so far
        previous: The episode's last triage, or None if this is the first
    """

    if previous is not None:
        if previous.urgent:
            return True
    return reading.urgent_probability >= URGENT_THRESHOLD

from __future__ import annotations

from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    """Supply time to application code through an injected dependency."""

    def now(self) -> datetime:
        """Return the current time as a timezone-aware timestamp."""
        ...


class IdFactory(Protocol):
    """Generate record identifiers for the application layer."""

    def new(self, prefix: str) -> str:
        """Return a fresh identifier using the supplied prefix.

        Args:
            prefix: What the id is for, such as "episode" or "referral"
        """
        ...

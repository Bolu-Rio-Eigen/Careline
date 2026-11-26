from __future__ import annotations

import uuid
from datetime import UTC, datetime


class SystemClock:
    """Supply the current wall-clock time as an aware UTC timestamp."""

    def now(self) -> datetime:
        """Read the current timestamp in UTC."""

        return datetime.now(UTC)


class UuidFactory:
    """Build record IDs from a prefix and a randomly generated UUID fragment."""

    def new(self, prefix: str) -> str:
        """Generate a new identifier for the requested record prefix.

        Args:
            prefix: What the id is for, such as "episode"
        """

        return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"

from __future__ import annotations

from typing import Protocol

from careline.schemas.callback import CallbackStatus


class CallbackDialer(Protocol):
    """Start the telephony leg for a queued return call."""

    async def dial(self, room_name: str, phone_number: str, request_id: str) -> CallbackStatus:
        """Dial the saved number and report whether the SIP participant answered.

        Args:
            room_name: The room the callback call takes place in
            phone_number: The caller's saved phone number
            request_id: The callback, so the agent knows which episode to carry on

        Returns:
            CONNECTED when the caller answered, NO_ANSWER when they did not or
            were busy, and FAILED when the call could not be placed
        """
        ...

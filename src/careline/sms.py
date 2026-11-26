from __future__ import annotations

from abc import ABC, abstractmethod

import httpx


class SmsDeliveryError(RuntimeError):
    """The provider request failed and the delivery job must decide whether to retry it."""


class SmsProvider(ABC):
    """Send a text through the configured HTTP API with a ten-second request timeout."""

    def __init__(self, url: str, headers: dict[str, str]) -> None:
        """Create the SMS provider's HTTP client for the chosen endpoint.

        Args:
            url: The company's send-SMS address
            headers: Headers every request carries, such as the API token
        """

        self._url = url
        self._client = httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(10.0))

    @abstractmethod
    def payload(self, destination: str, body: str) -> dict[str, object]:
        """Translate the recipient and message body into the provider's request format.

        Args:
            destination: The phone number, such as +2348031234567
            body: The message text
        """

    async def send(self, destination: str, body: str) -> None:
        """Submit one SMS request and convert HTTP errors into a delivery error.

        Args:
            destination: The phone number, such as +2348031234567
            body: The message text
        """

        name = type(self).__name__
        try:
            response = await self._client.post(self._url, json=self.payload(destination, body))
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            reply = error.response.text[:300]
            raise SmsDeliveryError(f"{name} returned HTTP {status}: {reply}") from error
        except httpx.RequestError as error:
            reason = type(error).__name__
            raise SmsDeliveryError(f"{name} could not be reached: {reason}") from error

    async def close(self) -> None:
        """Release the provider's HTTP client."""

        await self._client.aclose()


class SendchampSmsProvider(SmsProvider):
    """Send CareLine messages through the Sendchamp outbound SMS endpoint."""

    def __init__(self, *, url: str, token: str, sender_id: str, route: str) -> None:
        """Configure Sendchamp's access token, sender, endpoint, and delivery route.

        Args:
            url: Sendchamp's send-SMS address, sandbox or live
            token: Sendchamp access key
            sender_id: The sender name callers see
            route: Sendchamp delivery route, such as dnd or non_dnd
        """

        super().__init__(url, {"Authorization": f"Bearer {token}"})
        self._sender_id = sender_id
        self._route = route

    def payload(self, destination: str, body: str) -> dict[str, object]:
        """Build a Sendchamp request with the recipient digits in the expected list format.

        Args:
            destination: The phone number, such as +2348031234567
            body: The message text
        """

        return {
            "to": [destination.removeprefix("+")],
            "sender_name": self._sender_id,
            "message": body,
            "route": self._route,
        }


class TermiiSmsProvider(SmsProvider):
    """Send CareLine messages through Termii using a key in the JSON payload."""

    def __init__(self, *, url: str, api_key: str, sender_id: str, channel: str) -> None:
        """Configure the Termii endpoint, API key, sender ID, and channel.

        Args:
            url: Termii's send-SMS address
            api_key: Termii API key
            sender_id: The sender id approved in the Termii dashboard
            channel: Termii channel, such as dnd or generic
        """

        super().__init__(url, {})
        self._api_key = api_key
        self._sender_id = sender_id
        self._channel = channel

    def payload(self, destination: str, body: str) -> dict[str, object]:
        """Build a Termii request with the destination number in the provider's digits-only format.

        Args:
            destination: The phone number, such as +2348031234567
            body: The message text
        """

        return {
            "api_key": self._api_key,
            "to": destination.removeprefix("+"),
            "from": self._sender_id,
            "sms": body,
            "type": "plain",
            "channel": self._channel,
        }

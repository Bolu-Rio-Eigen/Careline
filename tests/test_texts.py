from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any

import httpx
import pytest

from careline.application.outbox_delivery import OutboxDeliveryService
from careline.schemas.commands import CreateCareEpisode
from careline.schemas.events import EpisodeActor
from careline.schemas.outbox import OutboxMessageDraft, OutboxStatus
from careline.services import Services
from careline.sms import SendchampSmsProvider, SmsDeliveryError, SmsProvider, TermiiSmsProvider
from tests.conftest import FakeClock


class SmsCompany:
    """Capture the provider's SMS requests and simulate a configurable run of HTTP 503 responses."""

    def __init__(self, failures: int = 0) -> None:
        """Configure the number of transient failures before the fake accepts a send.

        Args:
            failures: How many requests get a 503 before the rest succeed
        """

        self.failures = failures
        self.requests: list[dict[str, Any]] = []

    def connect(self, provider: SmsProvider) -> SmsProvider:
        """Attach the fake provider transport to the SMS client's HTTP requests.

        Args:
            provider: A real SMS provider
        """

        provider._client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))
        return provider

    def _handle(self, request: httpx.Request) -> httpx.Response:
        """Record the request and return the next simulated provider response.

        Args:
            request: The provider's request
        """

        if self.failures > 0:
            self.failures -= 1
            return httpx.Response(503, text="try later")
        self.requests.append(json.loads(request.content))
        return httpx.Response(200, json={"status": "success"})


def sendchamp() -> SendchampSmsProvider:
    """Configure a Sendchamp client with test credentials."""

    return SendchampSmsProvider(
        url="https://sms.test/send", token="t", sender_id="CareLine", route="dnd"
    )


@pytest.fixture
async def episode_id(services: Services, actor: EpisodeActor) -> str:
    """Create an episode to own the outbox messages used by the test."""

    episode = await services.episodes.create(
        CreateCareEpisode(call_session_id="call-texts", phone_lookup_key="lookup:texts"),
        actor=actor,
    )
    return episode.episode_id


def draft(episode_id: str, message_id: str, clock: FakeClock, **changes: Any) -> OutboxMessageDraft:
    """Prepare an outbox draft whose first attempt is due on the test clock.

    Args:
        episode_id: The episode it belongs to
        message_id: Its id
        clock: The test's clock
        changes: Fields to change, such as available_at or max_attempts
    """

    fields: dict[str, Any] = {
        "message_id": message_id,
        "episode_id": episode_id,
        "destination": "+2348030000050",
        "body": f"body {message_id}",
        "available_at": clock.at,
        "max_attempts": 3,
        "created_at": clock.at,
    }
    fields.update(changes)
    return OutboxMessageDraft(**fields)


def delivery(
    services: Services, sms: SmsProvider, clock: FakeClock, worker: str = "w1"
) -> OutboxDeliveryService:
    """Configure outbox delivery with the test clock, repository, and mock provider.

    Args:
        services: The services, for the database
        sms: The SMS provider
        clock: The test's clock
        worker: The worker's name on its leases
    """

    return OutboxDeliveryService(
        services.repository,
        sms,
        clock,
        batch_size=10,
        concurrency=2,
        worker_id=worker,
        lease_seconds=60,
        retry_delay_seconds=1,
        retry_max_delay_seconds=60,
        logger=logging.getLogger("test"),
    )


async def test_only_due_texts_are_sent_and_marked_delivered(
    services: Services, episode_id: str
) -> None:
    clock = FakeClock()
    company = SmsCompany()
    await services.repository.enqueue_outbox_message(draft(episode_id, "now", clock))
    later = clock.at + timedelta(hours=1)
    await services.repository.enqueue_outbox_message(
        draft(episode_id, "later", clock, available_at=later)
    )

    sent = await delivery(services, company.connect(sendchamp()), clock).run_once()

    assert sent == 1
    assert company.requests == [
        {"to": ["2348030000050"], "sender_name": "CareLine", "message": "body now", "route": "dnd"}
    ]
    message = await services.repository.get_outbox_message("now")
    assert message is not None
    assert message.status is OutboxStatus.DELIVERED


async def test_a_text_being_sent_is_not_taken_by_another_worker(
    services: Services, episode_id: str
) -> None:
    clock = FakeClock()
    repository = services.repository
    await repository.enqueue_outbox_message(draft(episode_id, "busy", clock))
    lease_until = clock.at + timedelta(seconds=60)

    first = await repository.claim_outbox_message("busy", "w1", clock.at, lease_until)
    second = await repository.claim_outbox_message("busy", "w2", clock.at, lease_until)
    clock.advance(seconds=61)
    taken_over = await repository.claim_outbox_message(
        "busy", "w2", clock.at, clock.at + timedelta(seconds=60)
    )

    assert first is not None
    assert second is None
    assert taken_over is not None
    assert await repository.acknowledge_outbox_message("busy", "w1", clock.at) is None


async def test_a_failing_text_is_retried_then_set_aside(
    services: Services, episode_id: str
) -> None:
    clock = FakeClock()
    company = SmsCompany(failures=5)
    job = delivery(services, company.connect(sendchamp()), clock)
    await services.repository.enqueue_outbox_message(
        draft(episode_id, "flaky", clock, max_attempts=2)
    )

    await job.run_once()
    first = await services.repository.get_outbox_message("flaky")
    assert first is not None
    assert first.status is OutboxStatus.PENDING
    assert first.attempts == 1
    assert first.available_at > clock.at

    clock.at = first.available_at
    await job.run_once()
    second = await services.repository.get_outbox_message("flaky")
    assert second is not None
    assert second.status is OutboxStatus.DEAD_LETTER
    assert second.last_error_type == "SmsDeliveryError"


async def test_finished_texts_are_deleted_after_thirty_days(
    services: Services, episode_id: str
) -> None:
    clock = FakeClock()
    await services.repository.enqueue_outbox_message(draft(episode_id, "sent", clock))
    await delivery(services, SmsCompany().connect(sendchamp()), clock).run_once()
    await services.repository.enqueue_outbox_message(
        draft(episode_id, "failed", clock, max_attempts=1)
    )
    await delivery(services, SmsCompany(failures=1).connect(sendchamp()), clock).run_once()
    later = clock.at + timedelta(days=60)
    await services.repository.enqueue_outbox_message(
        draft(episode_id, "waiting", clock, available_at=later)
    )

    clock.advance(days=31)
    removed = await services.repository.purge_finished_outbox(
        clock.at - timedelta(days=30), limit=100
    )

    assert removed == 2
    assert await services.repository.get_outbox_message("waiting") is not None


async def test_termii_gets_its_own_request_shape() -> None:
    company = SmsCompany()
    termii = TermiiSmsProvider(
        url="https://sms.test/send", api_key="k", sender_id="CareLine", channel="dnd"
    )

    await company.connect(termii).send("+2348030000051", "hello")

    assert company.requests == [
        {
            "api_key": "k",
            "to": "2348030000051",
            "from": "CareLine",
            "sms": "hello",
            "type": "plain",
            "channel": "dnd",
        }
    ]


async def test_a_refusal_from_the_sms_company_raises_a_delivery_error() -> None:
    provider = SmsCompany(failures=1).connect(sendchamp())

    with pytest.raises(SmsDeliveryError, match="HTTP 503"):
        await provider.send("+2348030000052", "hello")

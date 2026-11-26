from __future__ import annotations

import itertools
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from careline.agent.livekit_agent import CareLineAgent
from careline.agent.state import CallState
from careline.config import Settings
from careline.schemas.callback import CallbackStatus
from careline.schemas.commands import CreateCareEpisode, RecordTriage
from careline.schemas.events import EpisodeActor, EpisodeActorType
from careline.services import Services, build_services

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Build isolated test settings using a temporary SQLite database and no local dotenv file."""

    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'careline.db'}",
        facility_registry_path=str(ROOT / "data" / "facility_registry.json"),
        spoken_places_path=str(ROOT / "data" / "spoken_places.json"),
        routing_provider="static",
        redis_url="",
        caller_lookup_hmac_secret="test-secret",
    )


@pytest.fixture
async def services(settings: Settings) -> AsyncIterator[Services]:
    """Start the application services against the test database and close them after the test."""

    built = build_services(settings)
    await built.repository.initialize()
    yield built
    await built.aclose()


@pytest.fixture
def actor() -> EpisodeActor:
    """Identify the agent that writes the test episode events."""

    return EpisodeActor(actor_type=EpisodeActorType.AGENT, actor_id="test-agent")


class FakeClock:
    """Provide a manually advanced clock for jobs and storage that depend on time."""

    def __init__(self) -> None:
        """Initialize the test clock to an aware UTC timestamp."""

        self.at = datetime.now(UTC)

    def now(self) -> datetime:
        """Return the timestamp currently held by the fake clock."""

        return self.at

    def advance(self, **delta: float) -> None:
        """Advance the fake timestamp by the requested interval.

        Args:
            delta: A timedelta's keyword arguments, such as minutes=20
        """

        self.at = self.at + timedelta(**delta)


class FakeDialer:
    """Record outbound callback attempts and return the scripted results without dialing."""

    def __init__(self, *outcomes: CallbackStatus) -> None:
        """Load the series of dial outcomes that the test wants to simulate.

        Args:
            outcomes: What each dial reports
        """

        self.outcomes = list(outcomes)
        self.dials: list[tuple[str, str]] = []

    async def dial(self, room_name: str, phone_number: str, request_id: str) -> CallbackStatus:
        """Save the attempted dial and return the next configured outcome.

        Args:
            room_name: The room the call would use
            phone_number: The number that would be rung
            request_id: The callback being dialled
        """

        self.dials.append((phone_number, request_id))
        if len(self.outcomes) > 1:
            return self.outcomes.pop(0)
        return self.outcomes[0]


class Call:
    """Drive the real agent through individual tools using the same call state as a session."""

    def __init__(self, services: Services, state: CallState, agent: CareLineAgent) -> None:
        """Keep the test call's state, services, and agent together.

        Args:
            services: The services the call uses
            state: The call's state
            agent: The agent whose tools are called
        """

        self.services = services
        self.state = state
        self.agent = agent
        self._call_ids = itertools.count(1)

    async def tool(self, tool_name: str, /, **arguments: Any) -> dict[str, Any]:
        """Invoke the named agent tool and decode the returned JSON.

        Args:
            tool_name: The tool's name
            arguments: The tool's arguments
        """

        context = SimpleNamespace(
            userdata=self.state,
            function_call=SimpleNamespace(
                call_id=f"{self.state.episode_id}-{next(self._call_ids)}"
            ),
        )
        text: str = await getattr(self.agent, tool_name)(context, **arguments)
        result: dict[str, Any] = json.loads(text)
        return result

    def offered_tools(self) -> set[str]:
        """List the currently published tool names for this phase of the call."""

        names: set[str] = set()
        for tool in self.agent.tools:
            names.add(tool.id)
        return names

    async def triage(self, urgent: float, unclear: float) -> None:
        """Save a synthetic triage assessment through the application service.

        Args:
            urgent: Probability the call is urgent
            unclear: Probability something said is unclear
        """

        await self.services.episodes.record_triage(
            RecordTriage(
                episode_id=self.state.episode_id,
                urgent_probability=urgent,
                unclear_probability=unclear,
            )
        )


async def start_call(services: Services, actor: EpisodeActor, phone: str) -> Call:
    """Create the state and agent for a new test call from the supplied phone number.

    Args:
        services: The services the call uses
        actor: The agent identity
        phone: The number the caller is calling from
    """

    episode = await services.episodes.create(
        CreateCareEpisode(call_session_id=f"call-{phone}", phone_lookup_key=f"lookup:{phone}"),
        actor=actor,
    )
    state = CallState(services=services, episode=episode, actor=actor, caller_phone_number=phone)
    agent = CareLineAgent(state, "welcome")
    await agent._refresh_tools(state)
    return Call(services, state, agent)

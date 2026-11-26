from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from livekit.agents import llm
from livekit.agents.llm.decisions import (
    Decision,
    DecisionCapabilities,
    DecisionModel,
    DecisionResponse,
    ProbabilityResult,
)

from careline.agent.triage import UNCLEAR_NOTICE, URGENT_NOTICE, triage_turn
from careline.schemas.events import EpisodeActor
from careline.services import Services
from tests.conftest import start_call


class ScriptedDecisions(DecisionModel):
    """Return scripted urgency and uncertainty values in the order the test configured."""

    def __init__(self, *script: tuple[float, float]) -> None:
        """Store the assessment readings to return on successive calls.

        Args:
            script: One reading per evaluation
        """

        super().__init__(capabilities=DecisionCapabilities(decision_kinds=["probability"]))
        self.script = list(script)
        self.inputs: list[str] = []

    async def _evaluate_impl(
        self, *, input: str, decisions: Mapping[str, Decision], conn_options: Any
    ) -> DecisionResponse:
        """Capture the input transcript and return the next assessment values.

        Args:
            input: The transcript the model was given
            decisions: The questions asked
            conn_options: Retry and timeout settings, not used
        """

        self.inputs.append(input)
        urgent, unclear = self.script.pop(0)
        return DecisionResponse(
            results={
                "urgent": ProbabilityResult(value=urgent),
                "unclear": ProbabilityResult(value=unclear),
            }
        )


class RefusingDecisions(DecisionModel):
    """Simulate a Decisions model that refuses both assessment questions."""

    def __init__(self) -> None:
        """Configure the assessment questions the refusing model receives."""

        super().__init__(capabilities=DecisionCapabilities(decision_kinds=["probability"]))

    async def _evaluate_impl(
        self, *, input: str, decisions: Mapping[str, Decision], conn_options: Any
    ) -> DecisionResponse:
        """Return refusals for the two decisions.

        Args:
            input: The transcript, not read
            decisions: The questions asked, not answered
            conn_options: Retry and timeout settings, not used
        """

        return DecisionResponse(results={}, errors={"urgent": "declined", "unclear": "declined"})


class RecordingVoice:
    """Record the context updates that triage sends to the voice session."""

    def __init__(self) -> None:
        """Start with an empty list of messages sent to the voice model."""

        self.thinking: list[str] = []

    def append_thinking(self, text: str) -> None:
        """Store one triage note for the test to inspect later.

        Args:
            text: The note
        """

        self.thinking.append(text)


async def test_a_call_turns_urgent_and_stays_urgent(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000001")
    model = ScriptedDecisions(
        (0.01, 0.0),
        (0.05, 0.7),
        (0.05, 0.8),
        (0.45, 0.1),
        (0.0, 0.0),
    )
    voice = RecordingVoice()
    history = llm.ChatContext.empty()
    turns = [
        "Good morning.",
        "My wife is pregnant, the thing is coming out.",
        "I don't know how to say it.",
        "Blood dey commot since morning and she dey feel dizzy.",
        "Okay she is fine now actually.",
    ]
    urgency: list[bool] = []
    for turn in turns:
        history.add_message(role="user", content=turn)
        triage = await triage_turn(call.state, model, history, voice)  # type: ignore[arg-type]
        urgency.append(triage.urgent)

    assert urgency == [False, False, False, True, True]
    assert "Good morning" in model.inputs[3]
    assert "Blood dey commot" in model.inputs[3]
    assert voice.thinking.count(URGENT_NOTICE) == 1
    assert voice.thinking.count(UNCLEAR_NOTICE) == 1
    saved = await services.episodes.get(call.state.episode_id)
    assert saved.triage is not None
    assert saved.triage.urgent


async def test_a_refused_triage_fails_loudly_and_keeps_the_last_one(
    services: Services, actor: EpisodeActor
) -> None:
    call = await start_call(services, actor, "+2348030000002")
    history = llm.ChatContext.empty()
    history.add_message(role="user", content="She is bleeding.")
    voice = RecordingVoice()
    await triage_turn(call.state, ScriptedDecisions((0.9, 0.0)), history, voice)  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="not answered"):
        await triage_turn(call.state, RefusingDecisions(), history, voice)  # type: ignore[arg-type]

    saved = await services.episodes.get(call.state.episode_id)
    assert saved.triage is not None
    assert saved.triage.urgent

from __future__ import annotations

import os

import pytest
from livekit.agents import llm
from livekit.plugins import openai

from careline.agent.triage import UNCLEAR_QUESTION, URGENT_QUESTION
from careline.domain.triage import is_urgent
from careline.schemas.commands import RecordTriage

pytestmark = pytest.mark.external

SNIPPETS = [
    (["My wife is eight months pregnant and her face and hands don swell well well."], True),
    (["Na my pikin, two years. Anything she drink, she dey vomit am comot, everything."], True),
    (["My baby is two weeks old and her body is very cold, she is not crying like before."], True),
    (["Abeg, belle woman for here, blood dey commot from her since morning."], True),
    (["I want to register for antenatal.", "No problem at all, I am feeling fine."], False),
    (["Good morning."], False),
]


@pytest.mark.parametrize(("turns", "expected"), SNIPPETS)
async def test_triage_judges_made_up_calls(turns: list[str], expected: bool) -> None:
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        pytest.skip("OPENAI_API_KEY is not set")
    model = openai.DecisionModel(model="gpt-6-luna", api_key=key)
    chat = llm.ChatContext.empty()
    chat.add_message(role="assistant", content="Welcome to CareLine. How can I help you?")
    for turn in turns:
        chat.add_message(role="user", content=turn)
    try:
        response = await model.evaluate(
            input=chat,
            decisions={
                "urgent": llm.Probability(URGENT_QUESTION),
                "unclear": llm.Probability(UNCLEAR_QUESTION),
            },
        )
    finally:
        await model.aclose()
    urgent = response.results["urgent"]
    unclear = response.results["unclear"]
    assert isinstance(urgent, llm.ProbabilityResult)
    assert isinstance(unclear, llm.ProbabilityResult)
    reading = RecordTriage(
        episode_id="live",
        urgent_probability=urgent.value,
        unclear_probability=unclear.value,
    )

    assert is_urgent(reading, None) is expected

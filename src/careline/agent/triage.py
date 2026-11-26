from __future__ import annotations

from livekit.agents import llm
from livekit.agents.llm.decisions import ProbabilityResult
from livekit.plugins.openai.realtime import GPTLiveSession

from careline.agent.state import CallState
from careline.domain.triage import UNCLEAR_THRESHOLD
from careline.schemas.commands import RecordTriage
from careline.schemas.episode import Triage

URGENT_QUESTION = """
This is a phone call to CareLine, a service in Nigeria that helps pregnant
women, women who have recently given birth, and the caregivers of babies and
young children reach health care. CareLine does not diagnose; it decides how
quickly the person must reach care. Judge from everything the caller has said
so far, in English, Nigerian Pidgin, Yoruba or any other language. The mother,
baby or child may be in danger and needs care today. Examples from WHO
guidance. In pregnancy, labour or after birth: any vaginal bleeding; fits
or convulsions; severe headache with blurred vision; fever and too weak to get
out of bed; severe abdominal pain; fast or difficult breathing; swelling of the
face or hands; waters breaking before labour or early; the baby moving less or
not at all; fainting. In a baby or young child: unable to drink or breastfeed;
vomiting everything; fits or convulsions; unusually sleepy, hard to wake or
unconscious; fast or difficult breathing; a young baby with fever or who feels
cold. These are examples, not a complete list: anything else the caller says
that could put the mother, baby or child at risk is urgent, and so is a caller
who says they fear something is seriously wrong.
""".strip()

UNCLEAR_QUESTION = """
In this phone call to CareLine, something the caller said about the health
problem is unclear, looks misheard, or contradicts something said earlier in
the call (for example they said there is no bleeding and later mention blood),
so it must be asked about again before anyone relies on it.
""".strip()

URGENT_NOTICE = """
CareLine's triage now treats this call as urgent: something the caller said may
be a danger sign. Keep replies short and focused on getting them to care
quickly, and do not go back to routine antenatal questions.
""".strip()

UNCLEAR_NOTICE = """
Something the caller said about the problem may have been misheard or
contradicts what they said earlier. Ask one short question to clear up only
that detail.
""".strip()


async def triage_turn(
    state: CallState,
    model: llm.DecisionModel,
    history: llm.ChatContext,
    voice: GPTLiveSession,
) -> Triage:
    """Assess the caller turn, save the decision, and update the voice model.

    The call's triage lock serializes evaluations against the running transcript.
    Save the assessment before sending the voice session a threshold-crossing
    notice. The episode retains an earlier urgent decision.

    Args:
        state: The call's state
        model: The Decisions model
        history: The conversation so far
        voice: The GPT-Live session, told when the call turns urgent or
            something said needs asking again
    """

    async with state.triage_lock:
        previous = state.episode.triage
        response = await model.evaluate(
            input=history,
            decisions={
                "urgent": llm.Probability(URGENT_QUESTION),
                "unclear": llm.Probability(UNCLEAR_QUESTION),
            },
        )
        if response.errors:
            raise RuntimeError(f"triage questions were not answered: {response.errors}")
        urgent = response.results["urgent"]
        unclear = response.results["unclear"]
        assert isinstance(urgent, ProbabilityResult)
        assert isinstance(unclear, ProbabilityResult)
        triage = await state.services.episodes.record_triage(
            RecordTriage(
                episode_id=state.episode_id,
                urgent_probability=urgent.value,
                unclear_probability=unclear.value,
            )
        )
        state.episode = state.episode.model_copy(update={"triage": triage})
    was_urgent = False
    was_unclear = False
    if previous is not None:
        was_urgent = previous.urgent
        was_unclear = previous.unclear_probability >= UNCLEAR_THRESHOLD
    if triage.urgent:
        if not was_urgent:
            voice.append_thinking(URGENT_NOTICE)
    if triage.unclear_probability >= UNCLEAR_THRESHOLD:
        if not was_unclear:
            voice.append_thinking(UNCLEAR_NOTICE)
    return triage

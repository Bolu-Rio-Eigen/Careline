from __future__ import annotations

from livekit import agents
from livekit.agents import AgentServer

from careline.agent.session import run_voice_session
from careline.config import get_settings

settings = get_settings()
server = AgentServer(
    ws_url=settings.livekit_url,
    api_key=settings.livekit_api_key.get_secret_value(),
    api_secret=settings.livekit_api_secret.get_secret_value(),
)


@server.rtc_session(agent_name=settings.careline_agent_name)
async def careline_voice_session(ctx: agents.JobContext) -> None:
    """Run the CareLine conversation for the SIP room assigned to this LiveKit job.

    Args:
        ctx: The LiveKit job LiveKit dispatched for the call room
    """

    await run_voice_session(ctx, settings)


if __name__ == "__main__":
    agents.cli.run_app(server)

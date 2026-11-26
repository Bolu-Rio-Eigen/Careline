from __future__ import annotations

import asyncio
import logging
import signal

from careline.config import get_settings
from careline.services import build_services

logger = logging.getLogger("careline.jobs")


async def run() -> None:
    """Start the configured jobs after storage is ready and close them on a signal."""

    settings = get_settings()
    services = build_services(settings)
    await services.repository.initialize()
    if settings.outbox_delivery_enabled:
        services.outbox_delivery_scheduler.start()
    if settings.retention_enabled:
        services.retention_scheduler.start()
    if settings.telephony_callback_enabled:
        services.callback_dispatch_scheduler.start()
    logger.info(
        "background jobs started",
        extra={"worker_id": services.worker_id, "redis_wake": bool(settings.redis_url)},
    )
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGINT, stopping.set)
    loop.add_signal_handler(signal.SIGTERM, stopping.set)
    try:
        await stopping.wait()
    finally:
        logger.info("background jobs stopping", extra={"worker_id": services.worker_id})
        await services.aclose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())

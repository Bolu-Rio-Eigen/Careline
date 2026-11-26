from __future__ import annotations

import math

from redis.asyncio import Redis

_KEY = "careline:jobs:outbox"


class RedisJobSignal:
    """Use a Redis list to wake the jobs process when new outbox work is committed."""

    def __init__(self, url: str) -> None:
        """Create the Redis client and configure the key used for notifications.

        Args:
            url: The Redis address, such as redis://localhost:6379/0
        """

        self._redis: Redis = Redis.from_url(url)

    async def notify(self) -> None:
        """Push an outbox wake-up and keep the list to one pending signal."""

        async with self._redis.pipeline(transaction=True) as pipeline:
            pipeline.lpush(_KEY, "1")
            pipeline.ltrim(_KEY, 0, 0)
            await pipeline.execute()

    async def wait(self, timeout_seconds: float) -> None:
        """Block until Redis provides a wake-up or the polling timeout expires.

        Args:
            timeout_seconds: The longest to wait
        """

        # Redis interprets BLPOP with a timeout of zero as an indefinite wait.
        # The shared Redis type also covers sync clients. This instance is async.
        await self._redis.blpop([_KEY], timeout=max(1, math.ceil(timeout_seconds)))  # type: ignore[misc]

    async def aclose(self) -> None:
        """Release the asynchronous Redis client."""

        await self._redis.aclose()

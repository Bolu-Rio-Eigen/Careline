from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress

PeriodicCallback = Callable[[], Awaitable[int]]
WakeWaiter = Callable[[float], Awaitable[None]]


class PeriodicTask:
    """Run an asynchronous job on its polling interval and accept an earlier wake-up signal.

    The jobs process owns one of these for each job: sending texts, ringing
    callbacks, and retention.
    """

    def __init__(
        self,
        callback: PeriodicCallback,
        *,
        poll_seconds: float,
        task_name: str,
        logger: logging.Logger,
        wake: WakeWaiter | None = None,
    ) -> None:
        """Store the work and wait settings until the scheduler is explicitly started.

        Args:
            callback: One pass of the job; returns how much work it found
            poll_seconds: How long to wait between passes
            task_name: The asyncio task's name, also used in logs
            logger: Where a failed pass is reported
            wake: Waits up to the given seconds for an outside "work is
                waiting" signal and returns early when one arrives; None
                polls only
        """

        self._callback = callback
        self._poll_seconds = poll_seconds
        self._task_name = task_name
        self._logger = logger
        self._wake = wake
        self._task: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()

    @property
    def running(self) -> bool:
        """Report whether this scheduler still owns an active task."""

        if self._task is None:
            return False
        return not self._task.done()

    def start(self) -> None:
        """Start the scheduler when there is no active task already running."""

        if self.running:
            return
        self._stopping.clear()
        self._task = asyncio.create_task(self._run(), name=self._task_name)

    async def close(self) -> None:
        """Cancel the scheduler and wait for the task to finish shutting down."""

        self._stopping.set()
        if self._task is None:
            return
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        """Run consecutive work passes and wait for the next poll or wake-up between passes."""

        while not self._stopping.is_set():
            try:
                await self._callback()
            except asyncio.CancelledError:
                raise
            except Exception:
                # Log the failed pass and let the next poll try the work again.
                self._logger.exception(
                    "periodic task iteration failed", extra={"task": self._task_name}
                )
            if self._wake is not None:
                stopping = asyncio.ensure_future(self._stopping.wait())
                woken = asyncio.ensure_future(self._wake(self._poll_seconds))
                try:
                    done, _ = await asyncio.wait(
                        {stopping, woken}, return_when=asyncio.FIRST_COMPLETED
                    )
                finally:
                    # Cancel the pending wait when the scheduler shuts down.
                    stopping.cancel()
                    woken.cancel()
                # Fall back to the normal polling interval if the wake-up source fails.
                if woken in done:
                    if woken.exception() is None:
                        continue
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=self._poll_seconds)
            except TimeoutError:
                continue

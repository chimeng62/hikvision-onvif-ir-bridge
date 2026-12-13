import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from app.isapi.engine import IsapiResult


class AutoStopRegistry:
    def __init__(self, stop_callback: Callable[[str], Awaitable[IsapiResult]]) -> None:
        self._stop_callback = stop_callback
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def cancel(self, username: str) -> None:
        task = self._tasks.pop(username, None)
        if task is not None:
            task.cancel()

    def replace(self, username: str, timeout_seconds: float) -> None:
        self.cancel(username)
        self._tasks[username] = asyncio.create_task(
            self._auto_stop(username, timeout_seconds)
        )

    async def _auto_stop(self, username: str, timeout_seconds: float) -> None:
        try:
            await asyncio.sleep(timeout_seconds)
            await self._stop_callback(username)
        except asyncio.CancelledError:
            return

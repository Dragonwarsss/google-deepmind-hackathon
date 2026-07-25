"""The single place real time and real sleeping enter the application."""

from __future__ import annotations

import asyncio
from datetime import datetime

from local_knowledge.domain.models import utc_now


class SystemClock:
    def now(self) -> datetime:
        return utc_now()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

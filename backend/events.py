"""Tiny in-process publish/subscribe used for the Server-Sent Events channel."""
from __future__ import annotations

import asyncio


class Bus:
    def __init__(self):
        self.subscribers: set[asyncio.Queue] = set()
        self.closing = False

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q) -> None:
        self.subscribers.discard(q)

    def publish(self, kind: str, **data) -> None:
        for q in list(self.subscribers):
            if not q.full():
                q.put_nowait({"type": kind, **data})

    def close(self) -> None:
        self.closing = True
        self.publish("shutdown")

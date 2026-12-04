import asyncio
from collections import defaultdict

from app.core.config import settings

_subscribers: dict[str, list[asyncio.Queue]] = defaultdict(list)


async def subscribe(camera_id: str):
    q: asyncio.Queue = asyncio.Queue(maxsize=settings.sse_queue_maxsize)
    _subscribers[camera_id].append(q)
    try:
        while True:
            yield await q.get()
    finally:
        _subscribers[camera_id].remove(q)
        if not _subscribers[camera_id]:
            del _subscribers[camera_id]


def _enqueue_latest(q: asyncio.Queue, data: dict) -> None:
    """Keep the newest notification when a subscriber falls behind."""
    if q.full():
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
    q.put_nowait(data)


async def broadcast(camera_id: str, data: dict) -> None:
    for q in list(_subscribers.get(camera_id, [])):
        _enqueue_latest(q, data)

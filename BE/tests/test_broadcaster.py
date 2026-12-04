import asyncio

from app.core import broadcaster


def test_broadcast_drops_oldest_event_for_slow_subscriber():
    queue = asyncio.Queue(maxsize=2)

    broadcaster._enqueue_latest(queue, {"id": 1})
    broadcaster._enqueue_latest(queue, {"id": 2})
    broadcaster._enqueue_latest(queue, {"id": 3})

    assert queue.get_nowait() == {"id": 2}
    assert queue.get_nowait() == {"id": 3}


def test_broadcast_delivers_to_each_subscriber():
    first = asyncio.Queue(maxsize=2)
    second = asyncio.Queue(maxsize=2)

    for queue in (first, second):
        broadcaster._enqueue_latest(queue, {"id": 1})

    assert first.get_nowait() == {"id": 1}
    assert second.get_nowait() == {"id": 1}

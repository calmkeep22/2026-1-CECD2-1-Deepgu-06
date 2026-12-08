import json
import logging
import re
from collections.abc import AsyncIterator

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.exceptions import AppException


logger = logging.getLogger(__name__)
_redis = Redis.from_url(
    settings.redis_url,
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=(settings.sse_stream_block_ms / 1000) + 5,
)
_STREAM_ID = re.compile(r"^(?:\$|\d+-\d+)$")


def _stream_key(camera_id: str) -> str:
    return f"deepgu:events:{camera_id}"


def validate_last_event_id(value: str | None) -> str:
    if value is None or value == "":
        return "$"
    if not _STREAM_ID.fullmatch(value):
        raise AppException(400, "INVALID_LAST_EVENT_ID", "잘못된 이벤트 커서입니다.")
    return value


async def broadcast(camera_id: str, data: dict) -> str:
    try:
        event_id = await _redis.xadd(
            _stream_key(camera_id),
            {"data": json.dumps(data, ensure_ascii=False, separators=(",", ":"))},
            maxlen=settings.sse_stream_maxlen,
            approximate=True,
        )
    except RedisError as exc:
        logger.exception("failed to persist SSE event camera=%s", camera_id)
        raise AppException(
            503,
            "SSE_EVENT_UNAVAILABLE",
            "실시간 알림을 저장하지 못했습니다.",
        ) from exc
    return str(event_id)


async def subscribe(
    camera_id: str,
    last_event_id: str | None = None,
) -> AsyncIterator[tuple[str, dict]]:
    cursor = validate_last_event_id(last_event_id)
    key = _stream_key(camera_id)
    while True:
        try:
            batches = await _redis.xread(
                {key: cursor},
                count=settings.sse_stream_read_count,
                block=settings.sse_stream_block_ms,
            )
        except RedisError as exc:
            logger.exception("failed to read SSE stream camera=%s", camera_id)
            raise AppException(
                503,
                "SSE_EVENT_UNAVAILABLE",
                "실시간 알림을 불러오지 못했습니다.",
            ) from exc

        for _, entries in batches:
            for event_id, fields in entries:
                cursor = str(event_id)
                try:
                    payload = json.loads(fields["data"])
                except (KeyError, TypeError, json.JSONDecodeError):
                    logger.warning(
                        "discarded malformed SSE entry camera=%s event_id=%s",
                        camera_id,
                        event_id,
                    )
                    continue
                yield cursor, payload

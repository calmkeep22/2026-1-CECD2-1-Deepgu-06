import hashlib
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
_PUBLISH_ONCE_SCRIPT = """
local existing = redis.call('GET', KEYS[1])
if existing then
    return existing
end
local stream_id = redis.call(
    'XADD', KEYS[2], 'MAXLEN', '~', ARGV[1], '*', 'data', ARGV[2]
)
redis.call('SET', KEYS[1], stream_id, 'EX', ARGV[3])
return stream_id
"""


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


async def broadcast_once(
    camera_id: str,
    data: dict,
    *,
    idempotency_key: str,
) -> str:
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()
    marker_key = f"deepgu:event-published:{digest}"
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    try:
        event_id = await _redis.eval(
            _PUBLISH_ONCE_SCRIPT,
            2,
            marker_key,
            _stream_key(camera_id),
            settings.sse_stream_maxlen,
            payload,
            settings.event_publish_idempotency_ttl_seconds,
        )
    except RedisError as exc:
        logger.exception(
            "failed to publish SSE event idempotently camera=%s key=%s",
            camera_id,
            idempotency_key,
        )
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

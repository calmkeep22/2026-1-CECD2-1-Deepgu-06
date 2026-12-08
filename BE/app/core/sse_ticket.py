import hashlib
import json
import logging
import secrets
from dataclasses import dataclass

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.exceptions import AppException


logger = logging.getLogger(__name__)
_KEY_PREFIX = "deepgu:sse-ticket:"
_redis = Redis.from_url(
    settings.redis_url,
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=1,
)


@dataclass(frozen=True)
class SseTicketClaims:
    user_id: int
    camera_id: str


def _key(ticket: str) -> str:
    digest = hashlib.sha256(ticket.encode()).hexdigest()
    return f"{_KEY_PREFIX}{digest}"


def issue_sse_ticket(*, user_id: int, camera_id: str) -> str:
    value = json.dumps({"user_id": user_id, "camera_id": camera_id})
    try:
        for _ in range(3):
            ticket = secrets.token_urlsafe(32)
            created = _redis.set(
                _key(ticket),
                value,
                ex=settings.sse_token_expire_seconds,
                nx=True,
            )
            if created:
                return ticket
    except RedisError as exc:
        logger.exception("failed to issue SSE ticket")
        raise AppException(503, "SSE_TICKET_UNAVAILABLE", "실시간 알림 인증을 사용할 수 없습니다.") from exc

    raise AppException(503, "SSE_TICKET_UNAVAILABLE", "실시간 알림 인증을 사용할 수 없습니다.")


def consume_sse_ticket(ticket: str) -> SseTicketClaims:
    if not ticket:
        raise AppException(401, "INVALID_SSE_TICKET", "유효하지 않은 실시간 알림 티켓입니다.")

    try:
        value = _redis.getdel(_key(ticket))
    except RedisError as exc:
        logger.exception("failed to consume SSE ticket")
        raise AppException(503, "SSE_TICKET_UNAVAILABLE", "실시간 알림 인증을 사용할 수 없습니다.") from exc

    if value is None:
        raise AppException(401, "INVALID_SSE_TICKET", "만료되었거나 이미 사용된 티켓입니다.")

    try:
        payload = json.loads(value)
        user_id = int(payload["user_id"])
        camera_id = str(payload["camera_id"]).strip()
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("discarded malformed SSE ticket payload")
        raise AppException(401, "INVALID_SSE_TICKET", "유효하지 않은 실시간 알림 티켓입니다.") from exc

    if user_id < 1 or not camera_id:
        raise AppException(401, "INVALID_SSE_TICKET", "유효하지 않은 실시간 알림 티켓입니다.")
    return SseTicketClaims(user_id=user_id, camera_id=camera_id)

import hashlib
import logging

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.exceptions import AppException


logger = logging.getLogger(__name__)
_redis = Redis.from_url(
    settings.redis_url,
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=1,
)
_INCREMENT_WITH_TTL = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
local ttl = redis.call('TTL', KEYS[1])
return {count, ttl}
"""


def _email_digest(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:24]


def check_login_rate_limit(*, client_ip: str, email: str) -> None:
    if settings.APP_ENV.lower() == "test":
        return
    ip = client_ip or "unknown"
    keys = (
        (f"deepgu:login:ip:{ip}", settings.login_ip_limit, settings.login_ip_window_seconds),
        (
            f"deepgu:login:pair:{ip}:{_email_digest(email)}",
            settings.login_pair_limit,
            settings.login_pair_window_seconds,
        ),
    )
    try:
        for key, limit, window in keys:
            count, ttl = _redis.eval(_INCREMENT_WITH_TTL, 1, key, window)
            if int(count) > limit:
                raise AppException(
                    429,
                    "TOO_MANY_LOGIN_ATTEMPTS",
                    f"로그인 시도가 너무 많습니다. {max(int(ttl), 1)}초 후 다시 시도해주세요.",
                )
    except AppException:
        raise
    except RedisError as exc:
        logger.exception("login rate limiter unavailable")
        if settings.APP_ENV.lower() == "production":
            raise AppException(503, "AUTH_GUARD_UNAVAILABLE", "로그인을 잠시 사용할 수 없습니다.") from exc


def clear_login_pair(*, client_ip: str, email: str) -> None:
    if settings.APP_ENV.lower() == "test":
        return
    try:
        _redis.delete(f"deepgu:login:pair:{client_ip or 'unknown'}:{_email_digest(email)}")
    except RedisError:
        logger.warning("failed to clear login rate limit", exc_info=True)


def check_registration_rate_limit(*, client_ip: str) -> None:
    if settings.APP_ENV.lower() == "test":
        return
    key = f"deepgu:register:ip:{client_ip or 'unknown'}"
    try:
        count, ttl = _redis.eval(
            _INCREMENT_WITH_TTL,
            1,
            key,
            settings.registration_ip_window_seconds,
        )
        if int(count) > settings.registration_ip_limit:
            raise AppException(
                429,
                "TOO_MANY_REGISTRATION_ATTEMPTS",
                f"가입 요청이 너무 많습니다. {max(int(ttl), 1)}초 후 다시 시도해주세요.",
            )
    except AppException:
        raise
    except RedisError as exc:
        logger.exception("registration rate limiter unavailable")
        if settings.APP_ENV.lower() == "production":
            raise AppException(503, "AUTH_GUARD_UNAVAILABLE", "가입 요청을 잠시 처리할 수 없습니다.") from exc


def revoke_jti(*, jti: str, expires_in_seconds: int) -> None:
    if settings.APP_ENV.lower() == "test":
        return
    try:
        _redis.set(
            f"deepgu:jwt:revoked:{jti}",
            "1",
            ex=max(expires_in_seconds, 1),
        )
    except RedisError as exc:
        logger.exception("failed to revoke access token")
        raise AppException(503, "LOGOUT_UNAVAILABLE", "로그아웃을 완료하지 못했습니다.") from exc


def is_jti_revoked(jti: str) -> bool:
    if settings.APP_ENV.lower() == "test":
        return False
    try:
        return bool(_redis.exists(f"deepgu:jwt:revoked:{jti}"))
    except RedisError as exc:
        logger.exception("token revocation store unavailable")
        if settings.APP_ENV.lower() == "production":
            raise AppException(503, "AUTH_GUARD_UNAVAILABLE", "인증을 확인할 수 없습니다.") from exc
        return False


def store_refresh_jti(*, user_id: int, jti: str, expires_in_seconds: int) -> None:
    if settings.APP_ENV.lower() == "test":
        return
    try:
        created = _redis.set(
            f"deepgu:jwt:refresh:{jti}",
            str(user_id),
            ex=max(expires_in_seconds, 1),
            nx=True,
        )
    except RedisError as exc:
        raise AppException(503, "AUTH_GUARD_UNAVAILABLE", "세션을 생성할 수 없습니다.") from exc
    if not created:
        raise AppException(503, "AUTH_GUARD_UNAVAILABLE", "세션을 생성할 수 없습니다.")


def consume_refresh_jti(*, user_id: int, jti: str) -> None:
    if settings.APP_ENV.lower() == "test":
        return
    try:
        stored_user_id = _redis.getdel(f"deepgu:jwt:refresh:{jti}")
    except RedisError as exc:
        raise AppException(503, "AUTH_GUARD_UNAVAILABLE", "세션을 확인할 수 없습니다.") from exc
    if stored_user_id != str(user_id):
        raise AppException(401, "INVALID_REFRESH_TOKEN", "유효하지 않은 세션입니다.")


def delete_refresh_jti(jti: str) -> None:
    if settings.APP_ENV.lower() == "test":
        return
    try:
        _redis.delete(f"deepgu:jwt:refresh:{jti}")
    except RedisError as exc:
        raise AppException(503, "LOGOUT_UNAVAILABLE", "로그아웃을 완료하지 못했습니다.") from exc

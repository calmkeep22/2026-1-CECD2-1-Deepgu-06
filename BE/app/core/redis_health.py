from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings


_redis = Redis.from_url(
    settings.redis_url,
    socket_connect_timeout=1,
    socket_timeout=1,
)


def check_redis_connection() -> bool:
    try:
        return bool(_redis.ping())
    except RedisError:
        return False

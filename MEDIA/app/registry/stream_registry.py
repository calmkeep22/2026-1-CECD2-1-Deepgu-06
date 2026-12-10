import json
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from threading import RLock
from typing import Protocol

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings


class StreamRegistryUnavailable(RuntimeError):
    """Raised when shared stream state cannot be read or changed safely."""


@contextmanager
def _translate_registry_errors():
    try:
        yield
    except (RedisError, ValueError, TypeError, KeyError) as exc:
        raise StreamRegistryUnavailable("shared stream registry is unavailable") from exc


@dataclass
class StreamRegistration:
    stream_key: str
    callback_url: str
    operation_id: str
    operation_version: int
    hls_url: str
    observed_status: str | None = None
    delivered_status: str | None = None
    retry_count: int = 0
    next_retry_at: float = 0.0

    def observe(self, status: str) -> None:
        if self.observed_status == status:
            return
        self.observed_status = status
        self.retry_count = 0
        self.next_retry_at = 0.0

    def delivery_is_due(self, status: str, now: float) -> bool:
        return self.delivered_status != status and now >= self.next_retry_at

    def record_delivery(
        self,
        status: str,
        *,
        delivered: bool,
        now: float,
        retry_delay: float,
    ) -> None:
        if delivered:
            self.delivered_status = status
            self.retry_count = 0
            self.next_retry_at = 0.0
            return
        self.retry_count += 1
        self.next_retry_at = now + retry_delay

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, value: str) -> "StreamRegistration":
        return cls(**json.loads(value))


@dataclass(frozen=True)
class DeliveryClaim:
    camera_id: str
    status: str
    token: str
    registration: StreamRegistration


class StreamRegistry(Protocol):
    def ping(self) -> bool: ...

    def register(self, camera_id: str, registration: StreamRegistration) -> bool: ...

    def discard(self, camera_id: str, registration: StreamRegistration) -> None: ...

    def remove(
        self,
        camera_id: str,
        operation_version: int,
    ) -> tuple[bool, StreamRegistration | None]: ...

    def get(self, camera_id: str) -> StreamRegistration | None: ...

    def items(self) -> list[tuple[str, StreamRegistration]]: ...

    def mark_initial_status(
        self,
        camera_id: str,
        registration: StreamRegistration,
        status: str,
    ) -> None: ...

    def claim_delivery(
        self,
        camera_id: str,
        status: str,
        now: float,
    ) -> DeliveryClaim | None: ...

    def complete_delivery(
        self,
        claim: DeliveryClaim,
        *,
        delivered: bool,
        now: float,
        retry_delay: float,
    ) -> None: ...


def _same_operation(left: StreamRegistration, right: StreamRegistration) -> bool:
    return (
        left.operation_id == right.operation_id
        and left.operation_version == right.operation_version
    )


class InMemoryStreamRegistry:
    """Contract-compatible registry used by unit tests."""

    def __init__(self) -> None:
        self._entries: dict[str, StreamRegistration] = {}
        self._versions: dict[str, int] = {}
        self._claims: dict[str, tuple[str, float]] = {}
        self._lock = RLock()

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()
            self._versions.clear()
            self._claims.clear()

    def ping(self) -> bool:
        return True

    def register(self, camera_id: str, registration: StreamRegistration) -> bool:
        with self._lock:
            known_version = self._versions.get(camera_id, 0)
            if registration.operation_version and registration.operation_version < known_version:
                return False
            if registration.operation_version:
                self._versions[camera_id] = registration.operation_version
            self._entries[camera_id] = replace(registration)
            return True

    def discard(self, camera_id: str, registration: StreamRegistration) -> None:
        with self._lock:
            current = self._entries.get(camera_id)
            if current is not None and _same_operation(current, registration):
                self._entries.pop(camera_id, None)
                self._claims.pop(camera_id, None)

    def remove(
        self,
        camera_id: str,
        operation_version: int,
    ) -> tuple[bool, StreamRegistration | None]:
        with self._lock:
            known_version = self._versions.get(camera_id, 0)
            current = self._entries.get(camera_id)
            if operation_version and operation_version < known_version:
                return False, replace(current) if current else None
            if operation_version:
                self._versions[camera_id] = operation_version
            removed = self._entries.pop(camera_id, None)
            self._claims.pop(camera_id, None)
            return True, replace(removed) if removed else None

    def get(self, camera_id: str) -> StreamRegistration | None:
        with self._lock:
            entry = self._entries.get(camera_id)
            return replace(entry) if entry else None

    def items(self) -> list[tuple[str, StreamRegistration]]:
        with self._lock:
            return [(camera_id, replace(entry)) for camera_id, entry in self._entries.items()]

    def mark_initial_status(
        self,
        camera_id: str,
        registration: StreamRegistration,
        status: str,
    ) -> None:
        with self._lock:
            current = self._entries.get(camera_id)
            if current is None or not _same_operation(current, registration):
                return
            current.observed_status = status
            current.delivered_status = status

    def claim_delivery(
        self,
        camera_id: str,
        status: str,
        now: float,
    ) -> DeliveryClaim | None:
        with self._lock:
            entry = self._entries.get(camera_id)
            if entry is None:
                return None
            entry.observe(status)
            if not entry.delivery_is_due(status, now):
                return None
            existing = self._claims.get(camera_id)
            if existing is not None and existing[1] > now:
                return None
            token = uuid.uuid4().hex
            self._claims[camera_id] = (
                token,
                now + settings.stream_delivery_claim_seconds,
            )
            return DeliveryClaim(camera_id, status, token, replace(entry))

    def complete_delivery(
        self,
        claim: DeliveryClaim,
        *,
        delivered: bool,
        now: float,
        retry_delay: float,
    ) -> None:
        with self._lock:
            active_claim = self._claims.get(claim.camera_id)
            if active_claim is None or active_claim[0] != claim.token:
                return
            entry = self._entries.get(claim.camera_id)
            if entry is not None and _same_operation(entry, claim.registration):
                entry.record_delivery(
                    claim.status,
                    delivered=delivered,
                    now=now,
                    retry_delay=retry_delay,
                )
            self._claims.pop(claim.camera_id, None)


class RedisStreamRegistry:
    def __init__(self, client: Redis | None = None) -> None:
        self._client = client or Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        self._prefix = settings.stream_registry_key_prefix.rstrip(":")

    def _entry_key(self, camera_id: str) -> str:
        return f"{self._prefix}:stream:{camera_id}"

    def _version_key(self, camera_id: str) -> str:
        return f"{self._prefix}:stream-version:{camera_id}"

    def _claim_key(self, camera_id: str) -> str:
        return f"{self._prefix}:stream-delivery:{camera_id}"

    def _lock_key(self, camera_id: str) -> str:
        return f"{self._prefix}:stream-lock:{camera_id}"

    @property
    def _index_key(self) -> str:
        return f"{self._prefix}:streams"

    def _lock(self, camera_id: str):
        return self._client.lock(
            self._lock_key(camera_id),
            timeout=settings.stream_registry_lock_seconds,
            blocking_timeout=settings.stream_registry_lock_seconds,
        )

    def _get_unlocked(self, camera_id: str) -> StreamRegistration | None:
        value = self._client.get(self._entry_key(camera_id))
        return StreamRegistration.from_json(value) if value else None

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except RedisError:
            return False

    def register(self, camera_id: str, registration: StreamRegistration) -> bool:
        with _translate_registry_errors():
            with self._lock(camera_id):
                known_version = int(self._client.get(self._version_key(camera_id)) or 0)
                if (
                    registration.operation_version
                    and registration.operation_version < known_version
                ):
                    return False
                pipe = self._client.pipeline(transaction=True)
                if registration.operation_version:
                    pipe.set(self._version_key(camera_id), registration.operation_version)
                pipe.set(self._entry_key(camera_id), registration.to_json())
                pipe.sadd(self._index_key, camera_id)
                pipe.execute()
                return True

    def discard(self, camera_id: str, registration: StreamRegistration) -> None:
        with _translate_registry_errors():
            with self._lock(camera_id):
                current = self._get_unlocked(camera_id)
                if current is None or not _same_operation(current, registration):
                    return
                pipe = self._client.pipeline(transaction=True)
                pipe.delete(self._entry_key(camera_id), self._claim_key(camera_id))
                pipe.srem(self._index_key, camera_id)
                pipe.execute()

    def remove(
        self,
        camera_id: str,
        operation_version: int,
    ) -> tuple[bool, StreamRegistration | None]:
        with _translate_registry_errors():
            with self._lock(camera_id):
                known_version = int(self._client.get(self._version_key(camera_id)) or 0)
                current = self._get_unlocked(camera_id)
                if operation_version and operation_version < known_version:
                    return False, current
                pipe = self._client.pipeline(transaction=True)
                if operation_version:
                    pipe.set(self._version_key(camera_id), operation_version)
                pipe.delete(self._entry_key(camera_id), self._claim_key(camera_id))
                pipe.srem(self._index_key, camera_id)
                pipe.execute()
                return True, current

    def get(self, camera_id: str) -> StreamRegistration | None:
        with _translate_registry_errors():
            return self._get_unlocked(camera_id)

    def items(self) -> list[tuple[str, StreamRegistration]]:
        with _translate_registry_errors():
            camera_ids = sorted(self._client.smembers(self._index_key))
            if not camera_ids:
                return []
            values = self._client.mget([self._entry_key(camera_id) for camera_id in camera_ids])
            items = []
            missing = []
            for camera_id, value in zip(camera_ids, values, strict=True):
                if value:
                    items.append((camera_id, StreamRegistration.from_json(value)))
                else:
                    missing.append(camera_id)
            if missing:
                self._client.srem(self._index_key, *missing)
            return items

    def mark_initial_status(
        self,
        camera_id: str,
        registration: StreamRegistration,
        status: str,
    ) -> None:
        with _translate_registry_errors():
            with self._lock(camera_id):
                current = self._get_unlocked(camera_id)
                if current is None or not _same_operation(current, registration):
                    return
                current.observed_status = status
                current.delivered_status = status
                self._client.set(self._entry_key(camera_id), current.to_json())

    def claim_delivery(
        self,
        camera_id: str,
        status: str,
        now: float,
    ) -> DeliveryClaim | None:
        with _translate_registry_errors():
            with self._lock(camera_id):
                entry = self._get_unlocked(camera_id)
                if entry is None:
                    return None
                entry.observe(status)
                self._client.set(self._entry_key(camera_id), entry.to_json())
                if not entry.delivery_is_due(status, now):
                    return None
                token = uuid.uuid4().hex
                claimed = self._client.set(
                    self._claim_key(camera_id),
                    token,
                    ex=settings.stream_delivery_claim_seconds,
                    nx=True,
                )
                if not claimed:
                    return None
                return DeliveryClaim(camera_id, status, token, entry)

    def complete_delivery(
        self,
        claim: DeliveryClaim,
        *,
        delivered: bool,
        now: float,
        retry_delay: float,
    ) -> None:
        with _translate_registry_errors():
            with self._lock(claim.camera_id):
                if self._client.get(self._claim_key(claim.camera_id)) != claim.token:
                    return
                current = self._get_unlocked(claim.camera_id)
                pipe = self._client.pipeline(transaction=True)
                if current is not None and _same_operation(current, claim.registration):
                    current.record_delivery(
                        claim.status,
                        delivered=delivered,
                        now=now,
                        retry_delay=retry_delay,
                    )
                    pipe.set(self._entry_key(claim.camera_id), current.to_json())
                pipe.delete(self._claim_key(claim.camera_id))
                pipe.execute()


def create_stream_registry() -> StreamRegistry:
    if settings.app_env.lower() == "test":
        return InMemoryStreamRegistry()
    return RedisStreamRegistry()

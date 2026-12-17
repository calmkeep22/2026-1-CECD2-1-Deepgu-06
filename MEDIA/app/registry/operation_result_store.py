import hashlib
import json
from copy import deepcopy
from contextlib import contextmanager
from threading import RLock
from typing import Callable, Protocol

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings


class IdempotencyConflict(RuntimeError):
    """Raised when an operation ID is reused for a different request."""


class OperationResultStoreUnavailable(RuntimeError):
    """Raised when idempotency state cannot be read or stored safely."""


class OperationResultStore(Protocol):
    def execute(
        self,
        operation_id: str,
        request_data: dict,
        action: Callable[[], dict],
    ) -> dict: ...


def _request_hash(request_data: dict) -> str:
    canonical = json.dumps(
        request_data,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _operation_key(operation_id: str) -> str:
    return hashlib.sha256(operation_id.encode("utf-8")).hexdigest()


@contextmanager
def _translate_store_errors():
    try:
        yield
    except IdempotencyConflict:
        raise
    except (RedisError, ValueError, TypeError, KeyError) as exc:
        raise OperationResultStoreUnavailable(
            "operation idempotency store is unavailable"
        ) from exc


class InMemoryOperationResultStore:
    """Contract-compatible operation result store used by unit tests."""

    def __init__(self) -> None:
        self._results: dict[str, tuple[str, dict]] = {}
        self._lock = RLock()

    def reset(self) -> None:
        with self._lock:
            self._results.clear()

    def execute(
        self,
        operation_id: str,
        request_data: dict,
        action: Callable[[], dict],
    ) -> dict:
        fingerprint = _request_hash(request_data)
        with self._lock:
            existing = self._results.get(operation_id)
            if existing is not None:
                existing_fingerprint, response = existing
                if existing_fingerprint != fingerprint:
                    raise IdempotencyConflict(
                        "operation_id was already used for a different request"
                    )
                return deepcopy(response)

            response = action()
            self._results[operation_id] = (fingerprint, deepcopy(response))
            return response


class RedisOperationResultStore:
    def __init__(self, client: Redis | None = None) -> None:
        self._client = client or Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        self._prefix = settings.stream_registry_key_prefix.rstrip(":")

    def _result_key(self, operation_key: str) -> str:
        return f"{self._prefix}:operation-result:{operation_key}"

    def _lock_key(self, operation_key: str) -> str:
        return f"{self._prefix}:operation-lock:{operation_key}"

    def execute(
        self,
        operation_id: str,
        request_data: dict,
        action: Callable[[], dict],
    ) -> dict:
        fingerprint = _request_hash(request_data)
        operation_key = _operation_key(operation_id)
        result_key = self._result_key(operation_key)
        lock = self._client.lock(
            self._lock_key(operation_key),
            timeout=settings.operation_lock_seconds,
            blocking_timeout=settings.operation_lock_seconds,
        )

        with _translate_store_errors():
            with lock:
                stored = self._client.get(result_key)
                if stored:
                    record = json.loads(stored)
                    if record["request_hash"] != fingerprint:
                        raise IdempotencyConflict(
                            "operation_id was already used for a different request"
                        )
                    return record["response"]

                response = action()
                record = {
                    "request_hash": fingerprint,
                    "response": response,
                }
                self._client.set(
                    result_key,
                    json.dumps(
                        record,
                        ensure_ascii=False,
                        separators=(",", ":"),
                        sort_keys=True,
                    ),
                    ex=settings.operation_result_ttl_seconds,
                )
                return response


def create_operation_result_store() -> OperationResultStore:
    if settings.app_env.lower() == "test":
        return InMemoryOperationResultStore()
    return RedisOperationResultStore()

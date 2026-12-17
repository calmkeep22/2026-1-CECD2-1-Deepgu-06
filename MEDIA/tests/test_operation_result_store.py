from collections import defaultdict
from threading import RLock

import pytest
from redis.exceptions import RedisError

from app.registry.operation_result_store import (
    IdempotencyConflict,
    OperationResultStoreUnavailable,
    RedisOperationResultStore,
)


class _FakeRedis:
    def __init__(self):
        self.values = {}
        self.expirations = {}
        self.locks = defaultdict(RLock)

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, *, ex=None):
        self.values[key] = value
        self.expirations[key] = ex
        return True

    def lock(self, key, **_kwargs):
        return self.locks[key]


def test_redis_store_shares_cached_result_across_instances():
    redis = _FakeRedis()
    first = RedisOperationResultStore(client=redis)
    second = RedisOperationResultStore(client=redis)
    executions = []
    request = {"command_type": "START", "camera_id": "camera-01"}

    created = first.execute(
        "operation-01",
        request,
        lambda: executions.append("first") or {"status": "STARTING"},
    )
    cached = second.execute(
        "operation-01",
        request,
        lambda: executions.append("second") or {"status": "RUNNING"},
    )

    assert created == {"status": "STARTING"}
    assert cached == created
    assert executions == ["first"]
    assert list(redis.expirations.values()) == [86400]


def test_redis_store_rejects_operation_id_reuse_for_different_request():
    store = RedisOperationResultStore(client=_FakeRedis())
    store.execute(
        "operation-01",
        {"camera_id": "camera-01"},
        lambda: {"status": "STARTING"},
    )

    with pytest.raises(IdempotencyConflict):
        store.execute(
            "operation-01",
            {"camera_id": "camera-02"},
            lambda: {"status": "STARTING"},
        )


def test_redis_store_does_not_cache_failed_action():
    store = RedisOperationResultStore(client=_FakeRedis())
    attempts = []

    def fail():
        attempts.append("failed")
        raise RuntimeError("temporary failure")

    with pytest.raises(RuntimeError, match="temporary failure"):
        store.execute("operation-01", {"camera_id": "camera-01"}, fail)

    result = store.execute(
        "operation-01",
        {"camera_id": "camera-01"},
        lambda: attempts.append("succeeded") or {"status": "STARTING"},
    )

    assert result == {"status": "STARTING"}
    assert attempts == ["failed", "succeeded"]


def test_redis_store_maps_connection_failure():
    class FailingRedis(_FakeRedis):
        def get(self, key):  # noqa: ARG002
            raise RedisError("unavailable")

    store = RedisOperationResultStore(client=FailingRedis())

    with pytest.raises(OperationResultStoreUnavailable):
        store.execute(
            "operation-01",
            {"camera_id": "camera-01"},
            lambda: {"status": "STARTING"},
        )

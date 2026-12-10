from collections import defaultdict
from threading import RLock

import pytest
from redis.exceptions import RedisError

from app.registry.stream_registry import (
    RedisStreamRegistry,
    StreamRegistration,
    StreamRegistryUnavailable,
)


class _Pipeline:
    def __init__(self, client):
        self.client = client
        self.operations = []

    def set(self, *args, **kwargs):
        self.operations.append((self.client.set, args, kwargs))
        return self

    def delete(self, *args):
        self.operations.append((self.client.delete, args, {}))
        return self

    def sadd(self, *args):
        self.operations.append((self.client.sadd, args, {}))
        return self

    def srem(self, *args):
        self.operations.append((self.client.srem, args, {}))
        return self

    def execute(self):
        return [operation(*args, **kwargs) for operation, args, kwargs in self.operations]


class _FakeRedis:
    def __init__(self):
        self.values = {}
        self.sets = defaultdict(set)
        self.locks = defaultdict(RLock)

    def get(self, key):
        return self.values.get(key)

    def ping(self):
        return True

    def set(self, key, value, *, ex=None, nx=False):  # noqa: ARG002
        if nx and key in self.values:
            return False
        self.values[key] = str(value)
        return True

    def delete(self, *keys):
        deleted = 0
        for key in keys:
            deleted += int(self.values.pop(key, None) is not None)
        return deleted

    def sadd(self, key, *values):
        before = len(self.sets[key])
        self.sets[key].update(values)
        return len(self.sets[key]) - before

    def srem(self, key, *values):
        removed = 0
        for value in values:
            if value in self.sets[key]:
                self.sets[key].remove(value)
                removed += 1
        return removed

    def smembers(self, key):
        return set(self.sets[key])

    def mget(self, keys):
        return [self.get(key) for key in keys]

    def pipeline(self, transaction=True):  # noqa: ARG002
        return _Pipeline(self)

    def lock(self, key, **_kwargs):
        return self.locks[key]


def _registration(*, version: int, operation_id: str) -> StreamRegistration:
    return StreamRegistration(
        stream_key="stream-01",
        callback_url="http://backend/internal/streams/callback",
        operation_id=operation_id,
        operation_version=version,
        hls_url="/live/stream-01/index.m3u8",
    )


def test_redis_registry_shares_state_and_rejects_stale_commands():
    redis = _FakeRedis()
    first = RedisStreamRegistry(client=redis)
    second = RedisStreamRegistry(client=redis)

    current = _registration(version=2, operation_id="operation-02")
    stale = _registration(version=1, operation_id="operation-01")

    assert first.register("camera-01", current) is True
    assert second.get("camera-01") == current
    assert second.register("camera-01", stale) is False
    assert first.get("camera-01") == current

    accepted, removed = second.remove("camera-01", 3)

    assert accepted is True
    assert removed == current
    assert first.get("camera-01") is None
    assert first.register("camera-01", current) is False


def test_redis_registry_claims_one_callback_across_instances():
    redis = _FakeRedis()
    first = RedisStreamRegistry(client=redis)
    second = RedisStreamRegistry(client=redis)
    registration = _registration(version=1, operation_id="operation-01")
    first.register("camera-01", registration)
    first.mark_initial_status("camera-01", registration, "STARTING")

    claim = first.claim_delivery("camera-01", "RUNNING", 100.0)

    assert claim is not None
    assert second.claim_delivery("camera-01", "RUNNING", 100.0) is None

    second.complete_delivery(
        claim,
        delivered=False,
        now=100.0,
        retry_delay=2.0,
    )
    failed = first.get("camera-01")
    assert failed is not None
    assert failed.retry_count == 1
    assert failed.next_retry_at == 102.0

    assert first.claim_delivery("camera-01", "RUNNING", 101.0) is None
    retry = second.claim_delivery("camera-01", "RUNNING", 102.0)
    assert retry is not None
    first.complete_delivery(retry, delivered=True, now=102.0, retry_delay=0.0)

    delivered = second.get("camera-01")
    assert delivered is not None
    assert delivered.delivered_status == "RUNNING"
    assert delivered.retry_count == 0


def test_redis_registry_maps_connection_failures():
    class FailingRedis(_FakeRedis):
        def get(self, key):  # noqa: ARG002
            raise RedisError("unavailable")

    registry = RedisStreamRegistry(client=FailingRedis())

    with pytest.raises(StreamRegistryUnavailable):
        registry.get("camera-01")

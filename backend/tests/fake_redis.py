"""In-memory stand-in for the Redis commands the GPU pool and the queue placement use."""
from __future__ import annotations

from redis.exceptions import WatchError


class FakeRedis:
    """Lists keep the Redis orientation: index 0 is the left end and BRPOP takes the right end."""

    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self.sets: dict[str, set[str]] = {}
        self.keys: dict[str, str] = {}

    def exists(self, key: str) -> int:
        return 1 if key in self.keys else 0

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self.keys[key] = str(value)
        return True

    def set(self, key: str, value: str, ex: int | None = None, nx: bool = False):
        if nx and key in self.keys:
            return None
        self.keys[key] = str(value)
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            for table in (self.lists, self.hashes, self.zsets, self.sets, self.keys):
                if table.pop(key, None) is not None:
                    removed += 1
                    break
        return removed

    def lrange(self, key: str, start: int, end: int) -> list[str]:
        return self.lists.get(key, [])[start : end + 1 if end >= 0 else None]

    def llen(self, key: str) -> int:
        return len(self.lists.get(key, []))

    def lpush(self, key: str, *values) -> int:
        queue = self.lists.setdefault(key, [])
        for value in values:
            queue.insert(0, str(value))
        return len(queue)

    def rpush(self, key: str, *values) -> int:
        queue = self.lists.setdefault(key, [])
        queue.extend(str(value) for value in values)
        return len(queue)

    def blpop(self, key: str, timeout: int = 0):
        queue = self.lists.get(key)
        if not queue:
            return None
        return key, queue.pop()

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def hget(self, key: str, field: str):
        return self.hashes.get(key, {}).get(str(field))

    def hkeys(self, key: str) -> list[str]:
        return list(self.hashes.get(key, {}))

    def hmget(self, key: str, fields) -> list:
        return [self.hashes.get(key, {}).get(str(field)) for field in fields]

    def hdel(self, key: str, *fields) -> int:
        table = self.hashes.setdefault(key, {})
        return sum(1 for field in fields if table.pop(str(field), None) is not None)

    def hset(self, key: str, field, value) -> int:
        table = self.hashes.setdefault(key, {})
        fresh = str(field) not in table
        table[str(field)] = str(value)
        return int(fresh)

    def sadd(self, key: str, *members) -> int:
        table = self.sets.setdefault(key, set())
        fresh = [str(member) for member in members if str(member) not in table]
        table.update(fresh)
        return len(fresh)

    def srem(self, key: str, *members) -> int:
        table = self.sets.setdefault(key, set())
        removed = 0
        for member in members:
            if str(member) in table:
                table.remove(str(member))
                removed += 1
        return removed

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def scard(self, key: str) -> int:
        return len(self.sets.get(key, set()))

    def zadd(self, key: str, mapping: dict[str, float]) -> int:
        table = self.zsets.setdefault(key, {})
        for member, score in mapping.items():
            table[str(member)] = float(score)
        return len(mapping)

    def zcard(self, key: str) -> int:
        return len(self.zsets.get(key, {}))

    def zscore(self, key: str, member: str):
        return self.zsets.get(key, {}).get(str(member))

    def zrangebyscore(self, key: str, low, high) -> list[str]:
        floor = float("-inf") if str(low) == "-inf" else float(str(low).lstrip("("))
        ceiling = float("inf") if str(high) == "+inf" else float(str(high).lstrip("("))
        table = self.zsets.get(key, {})
        return [member for member, score in sorted(table.items(), key=lambda item: item[1]) if floor <= score <= ceiling]

    def zcount(self, key: str, low, high) -> int:
        return len(self.zrangebyscore(key, low, high))

    def zrem(self, key: str, *members) -> int:
        table = self.zsets.get(key, {})
        return sum(1 for member in members if table.pop(str(member), None) is not None)

    def zremrangebyscore(self, key: str, low, high) -> int:
        return self.zrem(key, *self.zrangebyscore(key, low, high))

    def eval(self, script: str, numkeys: int, *args):
        if "hget" in script and "hdel" in script:
            if "rpush" in script and numkeys == 2:
                in_use_key, pool_key, field, value = args[0], args[1], args[2], args[3]
                if self.hashes.get(in_use_key, {}).get(str(field)) == str(value):
                    self.hashes[in_use_key].pop(str(field))
                    self.rpush(pool_key, field)
                    return 1
                return 0
            key, field, value = args[0], args[1], args[2]
            if self.hashes.get(key, {}).get(str(field)) == str(value):
                self.hashes[key].pop(str(field))
                return 1
            return 0
        if "HEXISTS" in script and "HSET" in script:
            in_use_key, _pool_key, gpu_id, owner = args[:4]
            table = self.hashes.setdefault(in_use_key, {})
            if str(gpu_id) in table:
                return 0
            table[str(gpu_id)] = str(owner)
            return 1
        raise AssertionError(f"unexpected lua script in test: {script[:80]}")

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis: FakeRedis) -> None:
        self.redis = redis
        self.watched: str | None = None
        self.snapshot: list[str] = []
        self.queued: list[tuple] = []

    def __enter__(self) -> FakePipeline:
        return self

    def __exit__(self, *exc) -> None:
        return None

    def watch(self, key: str) -> None:
        self.watched = key
        self.snapshot = list(self.redis.lists.get(key, []))

    def lrange(self, key: str, start: int, end: int) -> list[str]:
        return self.redis.lrange(key, start, end)

    def multi(self) -> None:
        self.queued = []

    def delete(self, key: str) -> None:
        self.queued.append(("delete", key))

    def rpush(self, key: str, *values) -> None:
        self.queued.append(("rpush", key, *values))

    def execute(self) -> list:
        if self.watched is not None and self.redis.lists.get(self.watched, []) != self.snapshot:
            self.queued = []
            raise WatchError
        results = [getattr(self.redis, command[0])(*command[1:]) for command in self.queued]
        self.queued = []
        return results

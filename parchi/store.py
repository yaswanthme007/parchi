"""Short-lived state: slips, identities, risk and recent steps. Memory or Redis."""

from __future__ import annotations

import time
from typing import Protocol


class StoreError(RuntimeError):
    """The state store could not be reached."""


class Store(Protocol):
    async def get_many(self, keys: list[str]) -> list[str | None]: ...
    async def put_many(self, items: dict[str, str], ttl: int) -> None: ...
    async def claim(self, key: str, value: str, ttl: int) -> str: ...
    async def add(self, key: str, member: str, ttl: int) -> None: ...
    async def add_many(self, keys: list[str], member: str, ttl: int) -> None: ...
    async def drop(self, key: str) -> None: ...
    async def members(self, key: str) -> set[str]: ...
    async def size(self, key: str) -> int: ...
    async def incr(self, key: str, ttl: int) -> int: ...
    async def remember(self, key: str, value: str, keep: int, ttl: int) -> tuple[int, list[str]]: ...
    async def clear(self) -> None: ...


class MemoryStore:
    """For one process: local runs, tests and the hosted demo."""

    def __init__(self, max_keys: int = 500_000) -> None:
        self._data: dict[str, tuple[float, object]] = {}
        self._max = max_keys

    def _read(self, key: str):
        item = self._data.get(key)
        if item is None:
            return None
        if item[0] < time.monotonic():
            del self._data[key]
            return None
        return item[1]

    def _write(self, key: str, value: object, ttl: int) -> None:
        if len(self._data) >= self._max and key not in self._data:
            # Oldest first: dicts keep insertion order.
            for old in list(self._data)[: self._max // 20]:
                del self._data[old]
        self._data[key] = (time.monotonic() + ttl, value)

    async def get_many(self, keys):
        return [self._read(k) for k in keys]

    async def put_many(self, items, ttl):
        for key, value in items.items():
            self._write(key, value, ttl)

    async def claim(self, key, value, ttl):
        current = self._read(key)
        if current is None:
            self._write(key, value, ttl)
            return value
        return current

    async def add(self, key, member, ttl):
        members = self._read(key) or set()
        members.add(member)
        self._write(key, members, ttl)

    async def add_many(self, keys, member, ttl):
        for key in keys:
            await self.add(key, member, ttl)

    async def drop(self, key):
        self._data.pop(key, None)

    async def members(self, key):
        return set(self._read(key) or ())

    async def size(self, key):
        return len(self._read(key) or ())

    async def incr(self, key, ttl):
        value = int(self._read(key) or 0) + 1
        # Keep the first expiry, so a window really ends.
        expires = self._data[key][0] if key in self._data else time.monotonic() + ttl
        self._data[key] = (expires, value)
        return value

    async def remember(self, key, value, keep, ttl):
        """Append a value; return how many came before it, and the most recent of those."""
        count, past = self._read(key) or (0, [])
        self._write(key, (count + 1, [*past, value][-keep:]), ttl)
        return count, past

    async def clear(self):
        self._data.clear()


class RedisStore:
    """For several guard instances sharing one view."""

    def __init__(self, url: str = "", client=None, prefix: str = "parchi:") -> None:
        import redis.asyncio as redis

        self._errors = redis.RedisError
        self._r = client or redis.from_url(url, decode_responses=True, socket_timeout=2)
        self._p = prefix

    async def _run(self, call):
        try:
            return await call
        except (self._errors, OSError) as error:
            raise StoreError(str(error)) from error

    async def get_many(self, keys):
        return await self._run(self._r.mget([self._p + k for k in keys])) if keys else []

    async def put_many(self, items, ttl):
        if not items:
            return
        pipe = self._r.pipeline(transaction=False)
        for key, value in items.items():
            pipe.set(self._p + key, value, ex=ttl)
        await self._run(pipe.execute())

    async def claim(self, key, value, ttl):
        pipe = self._r.pipeline(transaction=True)
        pipe.set(self._p + key, value, ex=ttl, nx=True)
        pipe.get(self._p + key)
        return (await self._run(pipe.execute()))[1] or value

    async def add(self, key, member, ttl):
        pipe = self._r.pipeline(transaction=False)
        pipe.sadd(self._p + key, member)
        pipe.expire(self._p + key, ttl)
        await self._run(pipe.execute())

    async def add_many(self, keys, member, ttl):
        if not keys:
            return
        pipe = self._r.pipeline(transaction=False)
        for key in keys:
            pipe.sadd(self._p + key, member)
            pipe.expire(self._p + key, ttl)
        await self._run(pipe.execute())

    async def drop(self, key):
        await self._run(self._r.delete(self._p + key))

    async def members(self, key):
        return set(await self._run(self._r.smembers(self._p + key)))

    async def size(self, key):
        return await self._run(self._r.scard(self._p + key))

    async def incr(self, key, ttl):
        pipe = self._r.pipeline(transaction=True)
        pipe.set(self._p + key, 0, ex=ttl, nx=True)
        pipe.incr(self._p + key)
        return (await self._run(pipe.execute()))[1]

    async def remember(self, key, value, keep, ttl):
        key = self._p + key
        pipe = self._r.pipeline(transaction=True)
        pipe.lrange(key, 0, -1)
        pipe.rpush(key, value)
        pipe.ltrim(key, -keep, -1)
        pipe.expire(key, ttl)
        pipe.incr(key + ":count")
        pipe.expire(key + ":count", ttl)
        done = await self._run(pipe.execute())
        return done[4] - 1, done[0]

    async def clear(self):
        async for key in self._r.scan_iter(self._p + "*"):
            await self._r.delete(key)

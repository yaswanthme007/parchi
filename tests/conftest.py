import asyncio
import contextlib

import httpx
import pytest

from bench import traffic
from bench.setup import client_for, make
from demo.data import PASSWORD, person


class World:
    """A demo portal with a guard in front, for one test."""

    def __init__(self, portal, guard, client, direct):
        self.portal, self.guard, self.http, self.direct = portal, guard, client, direct
        self.owners = traffic.ownership(portal)[0]

    async def sign_in(self, n: int, client=None) -> dict:
        body = {"username": person(n)["username"], "password": PASSWORD}
        reply = await (client or self.http).post("/api/login", json=body)
        return {"authorization": "Bearer " + reply.json()["token"]}

    def records_of(self, n: int) -> list[int]:
        return self.owners[5001 + n]

    async def events(self, **query) -> list[dict]:
        await self.guard.log.flush()
        return self.guard.log.recent(**query)


@contextlib.asynccontextmanager
async def world(mode="enforce", profile="profile", store=None, **options):
    portal, guard = make(mode, profile, **options)
    if store:
        guard.store = guard.engine.store = guard.engine.identities._store = store
    async with (
        client_for(guard.proxy_app(lifespan=False)) as client,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=portal), base_url="http://portal") as direct,
    ):
        yield World(portal, guard, client, direct)
    await guard.stop()


@pytest.fixture
def run():
    return asyncio.run

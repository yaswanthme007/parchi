import asyncio
import contextlib

import httpx
import pytest

from bench.setup import APPS, client_for, make
from demo.data import PASSWORD


class World:
    """A demo app with a guard in front, for one test."""

    def __init__(self, app, portal, guard, client, direct):
        self.app, self.portal, self.guard, self.http, self.direct = app, portal, guard, client, direct
        self.owners = app.ownership(portal)[0]

    async def sign_in(self, n: int, client=None) -> dict:
        body = {"username": self.app.person(n)["username"], "password": PASSWORD}
        reply = await (client or self.http).post("/api/login", json=body)
        return {"authorization": "Bearer " + reply.json()["token"]}

    def records_of(self, n: int) -> list[int]:
        return self.owners[5001 + n]

    async def events(self, **query) -> list[dict]:
        await self.guard.log.flush()
        return self.guard.log.recent(**query)


@contextlib.asynccontextmanager
async def world(mode="enforce", profile=None, store=None, app="town", **options):
    portal, guard = make(APPS[app], mode, profile, **options)
    if store:
        guard.store = guard.engine.store = guard.engine.identities._store = store
    async with (
        client_for(guard.proxy_app(lifespan=False)) as client,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=portal), base_url="http://portal") as direct,
    ):
        yield World(APPS[app], portal, guard, client, direct)
    await guard.stop()


@pytest.fixture
def run():
    return asyncio.run

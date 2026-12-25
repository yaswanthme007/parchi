"""Seeing an ID is not the same as being allowed to use it."""

import asyncio

import httpx
import jwt
from fakeredis import FakeAsyncRedis
from fastapi import Body, FastAPI

from bench.setup import client_for
from demo.data import person, records, shares
from parchi.app import Guard
from parchi.config import Settings
from parchi.openapi import ApiMap
from parchi.store import RedisStore

from .conftest import world


def test_an_id_hidden_next_to_your_own_earns_no_slip(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            mine, other = w.records_of(0)[0], w.records_of(9)[0]
            await w.http.get(f"/api/records/{mine}?record_id={other}", headers=ravi)
            assert (await w.http.get(f"/api/records/{other}", headers=ravi)).status_code == 404

    run(go())


def test_an_id_in_a_public_list_gives_no_right_to_open_or_change_it(run):
    async def go():
        async with world() as w:
            other = w.records_of(9)[0]

            @w.portal.get("/api/recent")
            async def recent():
                return [{"record_id": other, "kind": "Birth certificate"}]

            ravi = await w.sign_in(0)
            await w.http.get("/api/recent", headers=ravi)
            change = await w.http.put(f"/api/records/{other}/address", json={"address": "1 Bad Road"}, headers=ravi)
            assert change.status_code == 404
            reply = await w.http.get(f"/api/records/{other}", headers=ravi)
            assert reply.status_code == 404 and person(9)["pan"] not in reply.text
            assert "not permission" in (await w.events(kind="foreign_read"))[0]["reason"]

            # The owner sees the same list, and it does not get in their way.
            owner = await w.sign_in(9)
            await w.http.get("/api/recent", headers=owner)
            assert (await w.http.get(f"/api/records/{other}", headers=owner)).status_code == 200

    run(go())


def test_withdrawn_sharing_stops_working_at_once(run):
    async def go():
        async with world() as w:
            priya = await w.sign_in(1)
            shared = (await w.http.get("/api/me/shared", headers=priya)).json()[0]["record_id"]
            for _ in range(2):
                assert (await w.http.get(f"/api/records/{shared}", headers=priya)).status_code == 200
            with w.portal.state.db.begin() as db:
                db.execute(shares.delete().where(shares.c.record_id == shared))
            assert (await w.http.get(f"/api/records/{shared}", headers=priya)).status_code == 404
            assert "withdrawn" in (await w.events(kind="foreign_read"))[0]["reason"]

    run(go())


def test_a_record_that_changed_hands_is_closed_to_the_old_owner(run):
    async def go():
        async with world() as w:

            @w.portal.get("/api/deeds/{record_id}")
            async def deed(record_id: int):
                with w.portal.state.db.connect() as db:
                    query = records.select().where(records.c.record_id == record_id)
                    return dict(db.execute(query).first()._mapping)

            ravi = await w.sign_in(0)
            mine = w.records_of(0)[0]
            assert (await w.http.get(f"/api/deeds/{mine}", headers=ravi)).status_code == 200
            with w.portal.state.db.begin() as db:
                db.execute(records.update().where(records.c.record_id == mine).values(citizen_id=5010))
            assert (await w.http.get(f"/api/deeds/{mine}", headers=ravi)).status_code == 404

    run(go())


def test_a_session_ended_by_one_guard_is_ended_for_all(run):
    async def go():
        async def shared():
            store = RedisStore("redis://unused")
            store._r = redis
            return store

        redis = FakeAsyncRedis(decode_responses=True)
        async with world(store=await shared()) as one, world(store=await shared()) as two:
            # Same town behind both, so a token from one is good on the other.
            two.guard.client._transport = one.guard.client._transport
            ravi = await one.sign_in(0)
            assert (await two.http.get("/api/me/records", headers=ravi)).status_code == 200
            for n in range(5, 12):
                await one.http.get(f"/api/records/{one.records_of(n)[0]}", headers=ravi)
            assert (await two.http.get("/api/me/records", headers=ravi)).status_code == 401

    run(go())


def test_many_people_at_once_do_not_share_slips(run):
    async def go():
        async with world() as w:
            who = await asyncio.gather(*(w.sign_in(n) for n in range(10)))
            await asyncio.gather(*(w.http.get("/api/me/records", headers=h) for h in who))
            own = [w.http.get(f"/api/records/{w.records_of(n)[0]}", headers=h) for n, h in enumerate(who)]
            next_one = [w.http.get(f"/api/records/{w.records_of(n + 20)[0]}", headers=h) for n, h in enumerate(who)]
            replies = await asyncio.gather(*own, *next_one)
            assert [r.status_code for r in replies] == [200] * 10 + [404] * 10

    run(go())


def test_an_account_that_does_not_say_whose_it_is_cannot_be_used_in_a_form(run):
    """The balance names no owner. That is a reason for doubt, not a reason to let a transfer through."""
    bank, sent = FastAPI(), []

    @bank.get("/accounts/{account_id}")
    async def account(account_id: int):
        return {"account_id": account_id, "balance": 900}

    @bank.post("/transfers", status_code=201)
    async def transfer(body: dict = Body()):
        sent.append(body)
        return {"ok": True}

    async def go():
        settings = Settings(upstream="http://bank", mode="enforce", profile_path="none", database_url="sqlite://")
        guard = Guard(settings, transport=httpx.ASGITransport(app=bank), api=ApiMap.from_spec(bank.openapi()))
        me = {"authorization": "Bearer " + jwt.encode({"sub": "7", "role": "customer"}, "k" * 32)}
        async with client_for(guard.proxy_app(lifespan=False)) as http:
            reply = await http.post("/transfers", json={"account_id": 4411, "amount": 900}, headers=me)
        assert reply.status_code == 404 and not sent
        await guard.stop()

    run(go())

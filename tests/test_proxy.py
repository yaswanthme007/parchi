"""Transport, failure and console behaviour."""

import json

import httpx
from fakeredis import FakeAsyncRedis

from demo.data import person
from parchi.app import console_app
from parchi.store import RedisStore, StoreError

from .conftest import world


def test_works_the_same_on_redis(run):
    async def go():
        store = RedisStore("redis://unused")
        store._r = FakeAsyncRedis(decode_responses=True)
        async with world(store=store) as w:
            ravi = await w.sign_in(0)
            await w.http.get("/api/me/records", headers=ravi)
            assert (await w.http.get(f"/api/records/{w.records_of(0)[0]}", headers=ravi)).status_code == 200
            assert (await w.http.get(f"/api/records/{w.records_of(9)[0]}", headers=ravi)).status_code == 404
            swap = await w.http.post("/api/tax/summary", json={"pan": person(9)["pan"]}, headers=ravi)
            assert swap.status_code == 404
            events = json.dumps(await w.events())
            assert person(9)["pan"] not in events and "\\u2026" in events

            # Nothing personal is stored in readable form.
            dump = ""
            for key in await store._r.keys("*"):
                kind = await store._r.type(key)
                dump += key + str(
                    await (
                        store._r.get(key)
                        if kind == "string"
                        else store._r.smembers(key)
                        if kind == "set"
                        else store._r.lrange(key, 0, -1)
                    )
                )
            for secret in (
                person(9)["pan"],
                person(0)["pan"],
                person(0)["phone"],
                person(0)["email"],
                person(0)["name"],
            ):
                assert secret.lower() not in dump.lower()

    run(go())


def test_store_outage_closes_or_opens_as_configured(run):
    class Down:
        def __getattr__(self, name):
            async def fail(*args, **kwargs):
                raise StoreError("down")

            return fail

    async def go():
        for policy, expected in (("closed", 503), ("open", 200)):
            async with world(on_store_error=policy) as w:
                ravi = await w.sign_in(0)
                w.guard.store = w.guard.engine.store = w.guard.engine.identities._store = Down()
                assert (await w.http.get("/api/me", headers=ravi)).status_code == expected

    run(go())


def test_odd_requests_are_handled(run):
    async def go():
        async with world(max_body=1000) as w:
            ravi = await w.sign_in(0)
            big = await w.http.post("/api/otp/verify", json={"code": "x" * 2000}, headers=ravi)
            typed = {**ravi, "content-type": "application/json"}
            broken = await w.http.post("/api/otp/verify", content=b"{", headers=typed)
            slashes = await w.http.get("/api//records/101", headers=ravi)
            unknown = await w.http.get("/nothing/here", headers=ravi)
            assert [r.status_code for r in (big, broken, slashes, unknown)] == [413, 400, 400, 404]

    run(go())


def test_reply_is_passed_on_unchanged(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            through = await w.http.get("/api/me", headers=ravi)
            direct = await w.direct.get("/api/me", headers=ravi)
            assert through.content == direct.content
            assert through.headers["content-type"] == direct.headers["content-type"]

    run(go())


def test_app_that_is_down_gives_a_clear_error(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)

            def down(request):
                raise httpx.ConnectError("no route")

            w.guard.proxy.client = httpx.AsyncClient(transport=httpx.MockTransport(down))
            assert (await w.http.get("/api/me", headers=ravi)).status_code == 502

    run(go())


def test_console_needs_its_token_and_explains_findings(run):
    async def go():
        async with world(admin_token="let-me-in") as w:
            ravi = await w.sign_in(0)
            await w.http.get(f"/api/records/{w.records_of(9)[0]}", headers=ravi)
            transport = httpx.ASGITransport(app=console_app(w.guard))
            async with httpx.AsyncClient(transport=transport, base_url="http://console") as console:
                assert (await console.get("/api/events")).status_code == 401
                key = {"authorization": "Bearer let-me-in"}
                finding = (await console.get("/api/findings", headers=key)).json()[0]
                assert finding["endpoint"] == "GET /api/records/{record_id}"
                assert finding["certainty"] == "confirmed"
                assert "owner_id" in finding["python"]
                summary = (await console.get("/api/summary", headers=key)).json()
                assert summary["records_protected"] == 1 and summary["stopped"] == 1
                changed = await console.put("/api/mode", json={"mode": "shadow"}, headers=key)
                assert changed.json() == {"mode": "shadow"} and w.guard.engine.mode == "shadow"
                # Events carry IDs and field names, never the leaked values.
                events = json.dumps((await console.get("/api/events", headers=key)).json())
                assert person(9)["pan"] not in events and person(9)["name"] not in events

    run(go())

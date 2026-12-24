"""The hosted demo keeps visitors apart."""

import httpx

from demo.bundle import app, rooms
from demo.data import PASSWORD


def test_rooms_are_separate(run):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo") as web:
            one, two = [(await web.post("/demo/rooms")).json() for _ in range(2)]
            who = {}
            for room in (one, two):
                body = {"username": "ravi1", "password": PASSWORD}
                token = (await web.post(f"/r/{room['room']}/guarded/api/login", json=body)).json()["token"]
                who[room["room"]] = {"authorization": "Bearer " + token}
            a, b = one["room"], two["room"]
            await web.get(f"/r/{a}/guarded/api/me/records", headers=who[a])
            assert (await web.get(f"/r/{a}/guarded/api/records/150", headers=who[a])).status_code == 404
            assert (await web.get(f"/r/{a}/direct/api/records/150", headers=who[a])).status_code == 200
            assert {s["type"] for s in (await web.get(f"/demo/rooms/{a}/slips/5001")).json()} >= {"record"}

            key = {"authorization": "Bearer " + one["console_token"]}
            assert len((await web.get(f"/r/{a}/console/api/events", headers=key)).json()) == 1
            assert (await web.get(f"/r/{b}/console/api/events", headers=key)).status_code == 401
            crowd = (await web.post(f"/demo/rooms/{b}/crowd")).json()
            assert crowd["visits"] == 40 and crowd["stopped"] == 0
            assert (await web.get("/r/nope/direct/api/me")).status_code == 410
            await rooms.close()

    run(go())

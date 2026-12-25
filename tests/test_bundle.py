"""The hosted demo keeps visitors apart, and can learn in front of them."""

import httpx

from demo.bundle import app, rooms
from demo.data import PASSWORD


def test_rooms_are_separate(run):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo") as web:
            one, two = [(await web.post("/demo/rooms?app=town")).json() for _ in range(2)]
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


def test_the_shop_can_forget_and_learn_again_in_front_of_you(run):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo") as web:
            room = (await web.post("/demo/rooms")).json()["room"]
            shop, about = f"/r/{room}/guarded/api", f"/demo/rooms/{room}"
            body = {"username": "ravi1", "password": PASSWORD}

            async def confirm_without_paying() -> tuple[int, str]:
                who = {"authorization": "Bearer " + (await web.post(f"{shop}/login", json=body)).json()["token"]}
                await web.get(f"{shop}/products", headers=who)  # the page shows the products first
                order = await web.post(f"{shop}/orders", json={"items": [{"product_id": 1}]}, headers=who)
                n = order.json()["order_id"]
                await web.put(f"{shop}/orders/{n}/address", json={"address": "5 Lake Road"}, headers=who)
                reply = await web.post(f"{shop}/orders/{n}/confirm", headers=who)
                return reply.status_code, (await web.get(f"{about}/database/orders/{n}")).json()["status"]

            assert await confirm_without_paying() == (409, "Cart")
            assert (await web.post(f"{about}/forget")).json()["order"] == []
            assert await confirm_without_paying() == (200, "Confirmed")

            assert (await web.post(f"{about}/learn")).status_code == 202
            await rooms.get(room).lesson
            learned = (await web.get(f"{about}/lesson")).json()
            assert learned["watched"] == learned["of"]
            assert any("refund" in r["endpoint"] for r in learned["roles"])
            assert await confirm_without_paying() == (409, "Cart")
            assert (await web.post(f"{about}/crowd")).json()["stopped"] == 0
            await rooms.close()

    run(go())

"""The online shop: what a customer, a relative, support staff and an attacker can each do.

Every check on an order's state reads the shop's own database, not what the guard says.
"""

import asyncio

import pytest
from sqlalchemy import select

from demo import shop

from .conftest import world


def shop_world(**options):
    return world(app="shop", **options)


def state(w, order_id: int) -> dict:
    with w.portal.state.db.connect() as db:
        order = db.execute(select(shop.orders).where(shop.orders.c.order_id == order_id)).first()
        paid = db.execute(select(shop.payments.c.amount).where(shop.payments.c.order_id == order_id)).all()
    return {**order._mapping, "payments": [p.amount for p in paid]}


async def new_order(w, who) -> tuple[int, str]:
    await w.http.get("/api/products", headers=who)
    order = await w.http.post("/api/orders", json={"items": [{"product_id": 3}]}, headers=who)
    base = f"/api/orders/{order.json()['order_id']}"
    await w.http.put(base + "/address", json={"address": "5 Lake Road"}, headers=who)
    return order.json()["order_id"], base


def test_paid_order_completes_and_unpaid_order_stays_unconfirmed(run):
    async def go():
        async with shop_world() as w:
            ravi = await w.sign_in(0)
            unpaid, base = await new_order(w, ravi)
            assert (await w.http.post(base + "/confirm", headers=ravi)).status_code == 409
            assert state(w, unpaid)["status"] == "Cart" and state(w, unpaid)["payments"] == []

            paid, base = await new_order(w, ravi)
            assert (await w.http.post(base + "/pay", headers=ravi)).status_code == 200
            assert (await w.http.post(base + "/confirm", headers=ravi)).status_code == 200
            assert state(w, paid)["status"] == "Confirmed" and state(w, paid)["payments"] == [1799]

    run(go())


def test_the_same_unpaid_order_is_confirmed_when_nothing_is_in_front(run):
    async def go():
        async with shop_world() as w:
            ravi = await w.sign_in(0, w.direct)
            order = await w.direct.post("/api/orders", json={"items": [{"product_id": 3}]}, headers=ravi)
            order_id = order.json()["order_id"]
            assert (await w.direct.post(f"/api/orders/{order_id}/confirm", headers=ravi)).status_code == 200
            assert state(w, order_id)["status"] == "Confirmed" and state(w, order_id)["payments"] == []

    run(go())


def test_paying_again_after_a_slow_reply_charges_once(run):
    async def go():
        async with shop_world() as w:
            ravi = await w.sign_in(0)
            order_id, base = await new_order(w, ravi)
            for _ in range(3):
                assert (await w.http.post(base + "/pay", headers=ravi)).status_code == 200
            assert state(w, order_id)["payments"] == [1799]

    run(go())


def test_one_coupon_gives_one_discount_even_when_sent_together(run):
    async def go():
        async with shop_world() as w:
            ravi = await w.sign_in(0)
            order_id, base = await new_order(w, ravi)
            send = lambda: w.http.post(base + "/coupon", json={"code": "SAVE01A"}, headers=ravi)  # noqa: E731
            codes = sorted(r.status_code for r in await asyncio.gather(*(send() for _ in range(5))))
            assert codes == [200, 409, 409, 409, 409]
            assert state(w, order_id)["due"] == 1799 - shop.COUPON_VALUE

    run(go())


def test_strangers_order_stays_private_and_the_parcel_stays_on_its_way(run):
    async def go():
        async with shop_world() as w:
            ravi, other = await w.sign_in(0), w.records_of(9)[0]
            before = state(w, other)["address"]
            assert (await w.http.get("/api/recent", headers=ravi)).status_code == 200
            reply = await w.http.get(f"/api/orders/{other}", headers=ravi)
            assert reply.status_code == 404 and shop.person(9)["phone"] not in reply.text
            change = await w.http.put(f"/api/orders/{other}/address", json={"address": "1 Attacker Road"}, headers=ravi)
            assert change.status_code == 404 and state(w, other)["address"] == before

    run(go())


def test_order_numbers_in_a_public_list_open_nothing(run):
    async def go():
        async with shop_world() as w:
            ravi = await w.sign_in(0)
            recent = (await w.http.get("/api/recent", headers=ravi)).json()
            other = next(o["order_id"] for o in recent if o["order_id"] not in w.records_of(0))
            assert (await w.direct.get(f"/api/orders/{other}", headers=ravi)).status_code == 200  # the flaw is real
            assert (await w.http.get(f"/api/orders/{other}", headers=ravi)).status_code == 404

    run(go())


def test_relative_can_follow_a_parcel_but_not_redirect_it_until_sharing_ends(run):
    async def go():
        async with shop_world() as w:
            ravi, kiran = await w.sign_in(0), await w.sign_in(4)
            order_id = w.records_of(0)[-1]
            url = f"/api/orders/{order_id}"
            assert (await w.http.get(url, headers=kiran)).status_code == 404
            await w.http.get("/api/me/orders", headers=ravi)
            share = await w.http.post(url + "/viewers", json={"customer_id": 5005}, headers=ravi)
            assert share.status_code == 201

            listed = (await w.http.get("/api/me/shared", headers=kiran)).json()
            assert order_id in [o["order_id"] for o in listed]
            assert (await w.http.get(url, headers=kiran)).status_code == 200
            change = await w.http.put(url + "/address", json={"address": "9 New Road"}, headers=kiran)
            assert change.status_code == 404

            assert (await w.http.delete(url + "/viewers", headers=ravi)).status_code == 200
            assert (await w.http.get(url, headers=kiran)).status_code == 404

    run(go())


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_only_support_can_refund(run, mode):
    async def go():
        async with shop_world(mode=mode) as w:
            ravi, staff = await w.sign_in(0), await w.sign_in(60)
            mine, theirs = w.records_of(0)[0], w.records_of(3)[0]
            await w.http.get("/api/me/orders", headers=ravi)
            reply = await w.http.post(f"/api/orders/{mine}/refund", headers=ravi)
            event = (await w.events(kind="wrong_role"))[0]
            if mode == "shadow":  # the same event, but only an alert
                assert reply.status_code == 200 and event["action"] == "would_block"
            else:
                assert reply.status_code == 403 and event["action"] == "blocked"
                assert state(w, mine)["status"] != "Refunded"
            await w.http.get("/api/support/orders", headers=staff)
            assert (await w.http.post(f"/api/orders/{theirs}/refund", headers=staff)).status_code == 200
            assert state(w, theirs)["status"] == "Refunded"

    run(go())


def test_a_forged_support_token_does_not_unlock_refunds(run):
    async def go():
        import jwt

        async with shop_world() as w:
            fake = jwt.encode({"sub": "5001", "role": "support"}, "wrong" * 8)
            reply = await w.http.post(
                f"/api/orders/{w.records_of(9)[0]}/refund", headers={"authorization": f"Bearer {fake}"}
            )
            assert reply.status_code == 401
            assert state(w, w.records_of(9)[0])["status"] != "Refunded"

    run(go())


def test_support_can_work_before_the_guard_has_met_them(run):
    async def go():
        async with shop_world() as w:
            staff = await w.sign_in(60, w.direct)  # signed in while the guard was not looking
            assert (await w.http.get("/api/support/orders", headers=staff)).status_code == 200

    run(go())


def test_the_model_notices_a_stranger_without_any_rule(run):
    async def go():
        async with shop_world(mode="shadow") as w:
            ravi = await w.sign_in(0)
            await w.http.get("/api/me/orders", headers=ravi)
            await w.http.get(f"/api/orders/{w.records_of(0)[0]}", headers=ravi)
            assert not await w.events(kind="odd_sequence")
            await w.http.get(f"/api/orders/{w.records_of(9)[0]}", headers=ravi)
            assert (await w.events(kind="foreign_read"))[0]["evidence"]["model"]["agrees"]

    run(go())


def test_a_blocked_order_and_a_missing_one_look_the_same(run):
    async def go():
        async with world(app="shop") as w:
            ravi, blocked = await w.sign_in(0), w.records_of(9)[0]
            answers = [await w.http.get(f"/api/orders/{n}", headers=ravi) for n in (blocked, 999999)]
            assert answers[0].status_code == answers[1].status_code == 404
            assert answers[0].content == answers[1].content
            assert sorted(answers[0].headers) == sorted(answers[1].headers)

    run(go())

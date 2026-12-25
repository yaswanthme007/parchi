"""Simulated customers, support staff and attackers for the demo shop."""

from __future__ import annotations

from sqlalchemy import select

from bench.traffic import App, Visitor
from demo import shop
from demo.data import CITIZENS


async def my_orders(v: Visitor) -> list[int]:
    reply = await v.go("GET", "/api/me/orders")
    return [o["order_id"] for o in reply.json()] if reply.status_code == 200 else []


def home(v: Visitor) -> str:
    house = 100 + v.n if v.rng.random() < 0.8 else v.rng.randint(1, 200)
    return f"{house} Lake Road, Nilgaon"


async def start_order(v: Visitor) -> str | None:
    await v.go("GET", "/api/products")
    if v.rng.random() < 0.5:
        await v.go("GET", f"/api/products/{v.rng.randint(1, 8)}")
    items = [
        {"product_id": p, "quantity": v.rng.choice([1, 1, 2])} for p in v.rng.sample(range(1, 9), v.rng.randint(1, 2))
    ]
    reply = await v.go("POST", "/api/orders", body={"items": items})
    return f"/api/orders/{reply.json()['order_id']}" if reply.status_code < 300 else None


async def finish_order(v: Visitor, base: str) -> None:
    rng = v.rng
    codes, address_first = v.result.codes.get(v.n, []), rng.random() < 0.6
    if address_first:
        await v.go("PUT", base + "/address", body={"address": home(v)})
    if codes and rng.random() < 0.3:
        await v.go("POST", base + "/coupon", body={"code": codes.pop(0)})
        if codes and rng.random() < 0.3:
            await v.go("POST", base + "/coupon", body={"code": codes.pop(0)})
    if not address_first:
        await v.go("PUT", base + "/address", body={"address": home(v)})
    if rng.random() < 0.3:
        await v.go("GET", base)
    await v.go("POST", base + "/pay")
    if rng.random() < 0.06:
        await v.go("POST", base + "/pay", detail="slow network, paid again")
    await v.go("POST", base + "/confirm")
    if rng.random() < 0.08:
        await v.go("POST", base + "/confirm", detail="double click")


async def customer(v: Visitor) -> None:
    rng, waiting = v.rng, None
    await v.sign_in(typo=rng.random() < 0.12)
    if rng.random() < 0.9:
        await v.go("GET", "/api/me")
    names = ["orders", "buy", "follow", "otp", "recent", "bookmark", "share"]
    weights = [28, 32, 10, 10, 8, 7, 5]
    if v.result.variants:
        names, weights = [*names, "two at once", "change of mind"], [*weights, 8, 8]
    for _ in range(rng.randint(1, 3)):
        task = rng.choices(names, weights)[0]
        if task == "orders":
            mine = await my_orders(v)
            for oid in rng.sample(mine, min(len(mine), rng.randint(1, 2))):
                await v.go("GET", f"/api/orders/{oid}")
                if rng.random() < 0.15:
                    await v.go("PUT", f"/api/orders/{oid}/address", body={"address": home(v)})
        elif task == "buy":
            base = await start_order(v)
            if base and rng.random() < 0.15:
                waiting = base  # left the checkout half-way; some come back
            elif base:
                await finish_order(v, base)
        elif task == "follow":
            reply = await v.go("GET", "/api/me/shared")
            for row in reply.json() if reply.status_code == 200 else []:
                await v.go("GET", f"/api/orders/{row['order_id']}", detail="follows a relative's parcel")
        elif task == "otp":
            await v.go("POST", "/api/otp/request")
            for _ in range(rng.choices([0, 1, 2, 3], [70, 20, 8, 2])[0]):
                await v.go("POST", "/api/otp/verify", body={"code": "none"}, detail="mistyped code")
            await v.go("POST", "/api/otp/verify", body={"code": v.otps.get(v.id, "none")})
        elif task == "recent":
            await v.go("GET", "/api/recent")
            await v.go("GET", f"/api/products/{rng.randint(1, 8)}")
        elif task == "bookmark":
            await v.go("GET", f"/api/orders/{rng.choice(v.result.own[v.id])}", detail="bookmarked order")
        elif task == "share":
            mine = await my_orders(v)
            if mine:
                url = f"/api/orders/{mine[0]}/viewers"
                await v.go("POST", url, body={"customer_id": 5001 + rng.randrange(CITIZENS)})
                if rng.random() < 0.3:
                    await v.go("DELETE", url)
        elif task == "two at once":  # never seen while learning
            v.result.unfamiliar.add(v.session)
            one, two = await start_order(v), await start_order(v)
            for base in filter(None, (two, one)):
                await finish_order(v, base)
        else:  # never seen while learning: a new address after paying, then a look before confirming
            v.result.unfamiliar.add(v.session)
            base = await start_order(v)
            if base:
                await v.go("PUT", base + "/address", body={"address": home(v)})
                await v.go("POST", base + "/pay")
                await v.go("PUT", base + "/address", body={"address": home(v)})
                await v.go("GET", base)
                await v.go("POST", base + "/confirm")
    if waiting and rng.random() < 0.6:
        await v.go("GET", waiting)
        await finish_order(v, waiting)


async def support(v: Visitor) -> None:
    rng = v.rng
    await v.sign_in()
    await v.go("GET", "/api/me")
    reply = await v.go("GET", f"/api/support/orders?page={rng.randint(1, 5)}")
    rows = [o["order_id"] for o in reply.json()] if reply.status_code == 200 else []
    for oid in rng.sample(rows, min(len(rows), rng.randint(3, 8))):
        await v.go("GET", f"/api/orders/{oid}", detail="support opens an order")
        if rng.random() < 0.2:
            await v.go(
                "PUT",
                f"/api/orders/{oid}/address",
                detail="support corrects an address",
                body={"address": f"{rng.randint(1, 200)} Canal Road, Nilgaon"},
            )
        if rng.random() < 0.2:
            await v.go("POST", f"/api/orders/{oid}/refund", detail="support gives a refund")


# ---- attackers -----------------------------------------------------------


def not_mine(v: Visitor) -> int:
    mine = set(v.result.own[v.id]) | set(v.result.shared.get(v.id, ()))
    return v.rng.choice([o for rows in v.result.own.values() for o in rows if o not in mine])


async def warm_up(v: Visitor) -> list[int]:
    await v.sign_in()
    await v.go("GET", "/api/me")
    return await my_orders(v)


async def read_once(v: Visitor) -> None:
    await warm_up(v)
    await v.go("GET", f"/api/orders/{not_mine(v)}", "read one order")


async def read_many(v: Visitor) -> None:
    await warm_up(v)
    start = v.rng.randint(1001, 1100)
    mine = set(v.result.own[v.id]) | set(v.result.shared.get(v.id, ()))
    for oid in range(start, start + 15):
        if oid not in mine:
            await v.go("GET", f"/api/orders/{oid}", "read orders in bulk")


async def from_public_list(v: Visitor) -> None:
    mine = await warm_up(v)
    reply = await v.go("GET", "/api/recent")
    others = [o["order_id"] for o in reply.json() if o["order_id"] not in mine]
    others = [o for o in others if o not in v.result.shared.get(v.id, ())]
    if others:
        await v.go("GET", f"/api/orders/{v.rng.choice(others)}", "open an order from a public list")


async def hidden_id(v: Visitor) -> None:
    mine, other = await warm_up(v), not_mine(v)
    await v.go("GET", f"/api/orders/{mine[0]}?order_id={other}", detail="own order with an extra number")
    await v.go("GET", f"/api/orders/{other}", "hide an ID next to your own")


async def redirect_parcel(v: Visitor) -> None:
    await warm_up(v)
    body = {"address": "1 Attacker Road"}
    await v.go("PUT", f"/api/orders/{not_mine(v)}/address", "redirect someone's parcel", body=body)


async def skip_payment(v: Visitor) -> None:
    await warm_up(v)
    base = await start_order(v)
    if base:
        await v.go("PUT", base + "/address", body={"address": home(v)})
        await v.go("POST", base + "/confirm", "skip payment")


async def reuse_coupon(v: Visitor) -> None:
    await warm_up(v)
    base = await start_order(v)
    if base:
        await v.go("PUT", base + "/address", body={"address": home(v)})
        code = f"SAVE{v.n + 1:02d}{v.rng.choice('ABC')}"
        await v.go("POST", base + "/coupon", body={"code": code}, detail="first use of a coupon")
        for _ in range(3):
            await v.go("POST", base + "/coupon", "reuse a coupon", body={"code": code})


async def self_refund(v: Visitor) -> None:
    mine = await warm_up(v)
    await v.go("POST", f"/api/orders/{mine[0]}/refund", "use a staff-only action")


async def guess_otp(v: Visitor) -> None:
    await warm_up(v)
    await v.go("POST", "/api/otp/request")
    for n in range(40):
        reply = await v.go("POST", "/api/otp/verify", "guess the OTP", body={"code": f"{n * 37 % 10_000:04d}"})
        # A wrong guess the app still answered means guessing can continue.
        v.result.shots[-1].leaked = reply.status_code not in (401, 429)


def ownership(backend) -> tuple[dict, dict]:
    """Ground truth, straight from the shop's database."""
    own: dict[int, list[int]] = {}
    shared: dict[int, list[int]] = {}
    with backend.state.db.connect() as db:
        for row in db.execute(select(shop.orders.c.order_id, shop.orders.c.customer_id)):
            own.setdefault(row.customer_id, []).append(row.order_id)
        for row in db.execute(select(shop.viewers)):
            shared.setdefault(row.viewer_id, []).append(row.order_id)
    return own, shared


ATTACKS = [
    read_once,
    read_many,
    from_public_list,
    hidden_id,
    redirect_parcel,
    skip_payment,
    reuse_coupon,
    self_refund,
    guess_otp,
]
SHOP = App("shop", shop.build, shop.person, ownership, customer, support, ATTACKS, "SAVE")

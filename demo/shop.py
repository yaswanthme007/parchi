"""Nilgaon Bazaar: a small, fictional online shop with real kinds of mistakes in it.

Each planted flaw is marked FLAW. Everything else is written the way it should be.
Never deploy this without a guard, and never put real data in it.
"""

from __future__ import annotations

import os
import random

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table, delete, func, select, update

from . import data
from .backend import Backend, Code

meta = MetaData()
customers = Table(
    "customers",
    meta,
    Column("customer_id", Integer, primary_key=True),
    Column("username", String(40), unique=True, nullable=False),
    Column("password", String(128), nullable=False),
    Column("role", String(20), nullable=False),
    Column("name", String(80), nullable=False),
    Column("email", String(120), nullable=False),
    Column("phone", String(20), nullable=False),
)
products = Table(
    "products",
    meta,
    Column("product_id", Integer, primary_key=True),
    Column("title", String(80), nullable=False),
    Column("price", Integer, nullable=False),
)
orders = Table(
    "orders",
    meta,
    Column("order_id", Integer, primary_key=True),
    Column("customer_id", ForeignKey("customers.customer_id"), nullable=False, index=True),
    Column("address", String(160), nullable=False),
    Column("total", Integer, nullable=False),
    Column("due", Integer, nullable=False),
    Column("status", String(20), nullable=False),  # Cart, Paid, Confirmed, Delivered or Refunded
)
lines = Table(
    "order_lines",
    meta,
    Column("order_id", ForeignKey("orders.order_id"), primary_key=True),
    Column("product_id", ForeignKey("products.product_id"), primary_key=True),
    Column("quantity", Integer, nullable=False),
)
payments = Table(
    "payments",
    meta,
    # One row per order at most, so paying twice by accident cannot charge twice.
    Column("order_id", ForeignKey("orders.order_id"), primary_key=True),
    Column("amount", Integer, nullable=False),
)
coupons = Table(
    "coupons",
    meta,
    Column("code", String(20), primary_key=True),
    Column("customer_id", ForeignKey("customers.customer_id"), nullable=False),
    Column("value", Integer, nullable=False),
)
viewers = Table(
    "order_viewers",
    meta,
    Column("order_id", ForeignKey("orders.order_id"), primary_key=True),
    Column("viewer_id", ForeignKey("customers.customer_id"), primary_key=True),
)

PRODUCTS = [
    ("Steel water bottle", 449),
    ("Cotton bedsheet", 899),
    ("Pressure cooker", 1799),
    ("School bag", 1099),
    ("LED bulb, pack of 4", 399),
    ("Mixer grinder", 3299),
    ("Running shoes", 2199),
    ("Tea, 1 kg", 549),
]
COUPON_VALUE = 200


def person(n: int) -> dict:
    """The same made-up people as the town portal, as shop accounts."""
    p = data.person(n)
    staff = n >= data.CITIZENS
    return {
        "customer_id": p["citizen_id"],
        "username": f"support{n - data.CITIZENS + 1}" if staff else p["username"],
        "password": p["password"],
        "role": "support" if staff else "customer",
        **{k: p[k] for k in ("name", "email", "phone")},
    }


def reset(db) -> None:
    rng = random.Random(23)
    meta.drop_all(db)
    meta.create_all(db)
    bought, items, paid, shared, codes = [], [], [], [], []
    order_id = 1001
    for n in range(data.CITIZENS):
        for _ in range(rng.choice([2, 3, 3])):
            chosen = {p: rng.choice([1, 1, 2]) for p in rng.sample(range(len(PRODUCTS)), rng.choice([1, 2]))}
            total = sum(PRODUCTS[p][1] * q for p, q in chosen.items())
            bought.append(
                {
                    "order_id": order_id,
                    "customer_id": 5001 + n,
                    "address": f"{rng.randint(1, 220)} {rng.choice(data.STREETS)}, Nilgaon",
                    "total": total,
                    "due": 0,
                    "status": rng.choice(["Delivered", "Delivered", "Confirmed"]),
                }
            )
            items += [{"order_id": order_id, "product_id": p + 1, "quantity": q} for p, q in chosen.items()]
            paid.append({"order_id": order_id, "amount": total})
            order_id += 1
        codes += [{"code": f"SAVE{n + 1:02d}{c}", "customer_id": 5001 + n, "value": COUPON_VALUE} for c in "ABC"]
    # Some people let a family member follow a parcel: a good reason to open someone else's order.
    for n in range(0, data.CITIZENS, 4):
        first = next(o for o in bought if o["customer_id"] == 5001 + n)
        shared.append({"order_id": first["order_id"], "viewer_id": 5001 + n + 1})
    with db.begin() as tx:
        tx.execute(customers.insert(), [person(n) for n in range(data.CITIZENS + data.CLERKS)])
        tx.execute(
            products.insert(), [{"product_id": i + 1, "title": t, "price": p} for i, (t, p) in enumerate(PRODUCTS)]
        )
        tx.execute(orders.insert(), bought)
        tx.execute(lines.insert(), items)
        tx.execute(payments.insert(), paid)
        tx.execute(coupons.insert(), codes)
        tx.execute(viewers.insert(), shared)


class Line(BaseModel):
    product_id: int
    quantity: int = Field(default=1, ge=1, le=10)


class NewOrder(BaseModel):
    items: list[Line] = Field(min_length=1, max_length=20)


class Address(BaseModel):
    address: str = Field(min_length=3, max_length=160)


class Viewer(BaseModel):
    customer_id: int


def build(database_url: str = "sqlite://") -> FastAPI:
    db = data.connect(database_url)
    reset(db)
    base = Backend("Nilgaon Bazaar (fictional online shop)", db, customers, "customer_id")
    app, one, many, write, me = base.app, base.one, base.many, base.write, base.me

    async def support(user: dict = Depends(me)) -> dict:
        if user["role"] != "support":
            raise HTTPException(403, "Support staff only.")
        return user

    def any_order(order_id: int) -> dict:
        row = one(select(orders).where(orders.c.order_id == order_id))
        if not row:
            raise HTTPException(404, "Order not found.")
        return row

    def my_order(order_id: int, user: dict) -> dict:
        row = any_order(order_id)
        if row["customer_id"] != user["customer_id"]:
            raise HTTPException(404, "Order not found.")
        return row

    def change(row: dict, **values) -> dict:
        write(update(orders).where(orders.c.order_id == row["order_id"]).values(**values))
        return {**row, **values}

    base.add_sign_in()

    @app.get("/api/me")
    async def profile(user: dict = Depends(me)):
        return {k: user[k] for k in ("customer_id", "username", "name", "email", "phone")}

    # ---- looking around --------------------------------------------------

    @app.get("/api/products")
    async def all_products(user: dict = Depends(me)):
        return many(select(products))

    @app.get("/api/products/{product_id}")
    async def one_product(product_id: int, user: dict = Depends(me)):
        row = one(select(products).where(products.c.product_id == product_id))
        if not row:
            raise HTTPException(404, "Product not found.")
        return row

    @app.get("/api/recent")
    async def just_bought(user: dict = Depends(me)):
        """ "Someone just bought a pressure cooker." The order number has no reason to be here."""
        return many(
            select(orders.c.order_id, products.c.title)
            .join(lines, lines.c.order_id == orders.c.order_id)
            .join(products, products.c.product_id == lines.c.product_id)
            .where(orders.c.status == "Confirmed")
            .order_by(orders.c.order_id.desc())
            .limit(8)
        )

    # ---- orders ----------------------------------------------------------

    @app.get("/api/me/orders")
    async def my_orders(user: dict = Depends(me)):
        return many(
            select(orders.c.order_id, orders.c.status, orders.c.total).where(
                orders.c.customer_id == user["customer_id"]
            )
        )

    @app.get("/api/me/shared")
    async def shared_with_me(user: dict = Depends(me)):
        return many(
            select(orders.c.order_id, orders.c.status, customers.c.customer_id, customers.c.name.label("customer_name"))
            .join(viewers, viewers.c.order_id == orders.c.order_id)
            .join(customers, customers.c.customer_id == orders.c.customer_id)
            .where(viewers.c.viewer_id == user["customer_id"])
        )

    @app.get("/api/orders/{order_id}")
    async def order(order_id: int, user: dict = Depends(me)):
        row = any_order(order_id)  # FLAW 1: never asks whether this order belongs to `user`
        owner = one(select(customers).where(customers.c.customer_id == row["customer_id"]))
        paid = one(select(payments).where(payments.c.order_id == order_id))
        items = many(
            select(products.c.product_id, products.c.title, lines.c.quantity)
            .join(lines, lines.c.product_id == products.c.product_id)
            .where(lines.c.order_id == order_id)
        )
        return {
            **row,
            "customer_name": owner["name"],
            "phone": owner["phone"],
            "email": owner["email"],
            "paid": paid["amount"] if paid else 0,
            "items": items,
        }

    @app.post("/api/orders", status_code=201)
    async def start_order(form: NewOrder, user: dict = Depends(me)):
        wanted: dict[int, int] = {}
        for line in form.items:
            wanted[line.product_id] = wanted.get(line.product_id, 0) + line.quantity
        prices = {p["product_id"]: p["price"] for p in many(select(products).where(products.c.product_id.in_(wanted)))}
        if len(prices) != len(wanted):
            raise HTTPException(422, "No such product.")
        total = sum(prices[p] * q for p, q in wanted.items())
        values = {"customer_id": user["customer_id"], "address": "", "total": total, "due": total, "status": "Cart"}
        with db.begin() as tx:
            order_id = tx.execute(orders.insert().values(**values)).inserted_primary_key[0]
            rows = [{"order_id": order_id, "product_id": p, "quantity": q} for p, q in wanted.items()]
            tx.execute(lines.insert(), rows)
        return {"order_id": order_id, **values}

    @app.put("/api/orders/{order_id}/address")
    async def set_address(order_id: int, form: Address, user: dict = Depends(me)):
        # FLAW 2: anyone signed in can send anyone's parcel to a new address
        row = change(any_order(order_id), address=form.address)
        return {"order_id": order_id, "address": row["address"]}

    @app.post("/api/orders/{order_id}/coupon")
    async def use_coupon(order_id: int, form: Code, user: dict = Depends(me)):
        row = my_order(order_id, user)
        match = (coupons.c.code == form.code.upper()) & (coupons.c.customer_id == user["customer_id"])
        coupon = one(select(coupons).where(match))
        if not coupon or row["status"] != "Cart":
            raise HTTPException(422, "This coupon cannot be used here.")
        # FLAW 3: the coupon is never marked as used
        return change(row, due=max(0, row["due"] - coupon["value"]))

    @app.post("/api/orders/{order_id}/pay")
    async def pay(order_id: int, user: dict = Depends(me)):
        row = my_order(order_id, user)
        if one(select(payments).where(payments.c.order_id == order_id)):
            return row  # already paid: the same answer again, and no second charge
        write(payments.insert().values(order_id=order_id, amount=row["due"]))
        return change(row, due=0, status="Paid")

    @app.post("/api/orders/{order_id}/confirm")
    async def confirm(order_id: int, user: dict = Depends(me)):
        # FLAW 4: never checks that the order was paid
        return change(my_order(order_id, user), status="Confirmed")

    # ---- letting someone follow a parcel ---------------------------------

    @app.post("/api/orders/{order_id}/viewers", status_code=201)
    async def let_view(order_id: int, form: Viewer, user: dict = Depends(me)):
        my_order(order_id, user)
        if not one(select(customers.c.customer_id).where(customers.c.customer_id == form.customer_id)):
            raise HTTPException(422, "No such customer.")
        match = (viewers.c.order_id == order_id) & (viewers.c.viewer_id == form.customer_id)
        if not one(select(viewers).where(match)):
            write(viewers.insert().values(order_id=order_id, viewer_id=form.customer_id))
        return {"order_id": order_id, "shared": True}

    @app.delete("/api/orders/{order_id}/viewers")
    async def stop_sharing(order_id: int, user: dict = Depends(me)):
        my_order(order_id, user)
        write(delete(viewers).where(viewers.c.order_id == order_id))
        return {"order_id": order_id, "shared": False}

    base.add_otp()  # FLAW 5: no limit on wrong guesses

    # ---- support staff ---------------------------------------------------

    @app.get("/api/support/orders")
    async def queue(page: int = 1, user: dict = Depends(support)):
        return many(
            select(orders.c.order_id, orders.c.status, customers.c.customer_id, customers.c.name.label("customer_name"))
            .join(customers, customers.c.customer_id == orders.c.customer_id)
            .order_by(orders.c.order_id)
            .limit(20)
            .offset(20 * (max(page, 1) - 1))
        )

    @app.post("/api/orders/{order_id}/refund")
    async def refund(order_id: int, user: dict = Depends(me)):
        # FLAW 6: checks that someone is signed in, but not that they work here
        row = any_order(order_id)
        back = one(
            select(func.coalesce(func.sum(payments.c.amount), 0).label("n")).where(payments.c.order_id == order_id)
        )
        change(row, status="Refunded")
        return {"order_id": order_id, "status": "Refunded", "refunded": back["n"]}

    return app


def create_app() -> FastAPI:
    """For `uvicorn --factory demo.shop:create_app`."""
    return build(os.environ.get("PORTAL_DATABASE_URL", "sqlite://"))

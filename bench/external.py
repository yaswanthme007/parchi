"""Runs the guard, untrained, in front of two well-known vulnerable apps we did not write.

    docker run -d --rm --name parchi-vampi -e vulnerable=1 -e tokentimetolive=3600 -p 127.0.0.1:5055:5000 erev0s/vampi
    docker run -d --rm --name parchi-juice -p 127.0.0.1:3055:3000 bkimminich/juice-shop
    python -m bench.external

Every attack is first sent straight to the app, to prove the hole is real.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import sys

import httpx

from bench.setup import client_for
from parchi.app import Guard
from parchi.config import Settings
from parchi.openapi import ApiMap


class Check:
    def __init__(self, app: str) -> None:
        self.app, self.rows = app, []

    def add(self, kind: str, what: str, direct: int | None, guarded: int) -> None:
        if kind == "attack":
            good = direct is not None and direct < 300 and guarded in (401, 403, 404, 409, 429)
        else:
            good = guarded < 300
        self.rows.append(
            {"app": self.app, "kind": kind, "what": what, "direct": direct, "guarded": guarded, "ok": good}
        )


def guard_for(url: str, api: ApiMap) -> Guard:
    return Guard(
        Settings(upstream=url, mode="enforce", profile_path="none", database_url="sqlite://", hash_key="x"), api=api
    )


async def vampi(url: str) -> list[dict]:
    check, guard = Check("VAmPI"), guard_for(url, ApiMap.load("bench/vampi-openapi.yml"))
    async with httpx.AsyncClient(base_url=url, timeout=20) as direct, client_for(guard.proxy_app(False)) as guarded:
        (await direct.get("/createdb")).raise_for_status()

        async def sign_in(client, name, password):
            reply = await client.post("/users/v1/login", json={"username": name, "password": password})
            return {"authorization": "Bearer " + reply.json()["auth_token"]}

        people = [("name1", "pass1"), ("name2", "pass2"), ("admin", "pass1")]
        who = {name: await sign_in(guarded, name, password) for name, password in people}
        books = (await direct.get("/books/v1")).json()["Books"]
        owned = {b["user"]: b["book_title"] for b in books}

        for name in who:  # everyone browses first, as people do
            check.add("normal", "list books", None, (await guarded.get("/books/v1", headers=who[name])).status_code)
        for name in who:
            path = f"/books/v1/{owned[name]}"
            check.add("normal", "open own book", None, (await guarded.get(path, headers=who[name])).status_code)
        new = {"book_title": "mine" + secrets.token_hex(3), "secret": "s"}
        added = await guarded.post("/books/v1", json=new, headers=who["name1"])
        check.add("normal", "add a book", None, added.status_code)
        opened = await guarded.get(f"/books/v1/{new['book_title']}", headers=who["name1"])
        check.add("normal", "open the new book", None, opened.status_code)
        mail = await guarded.put("/users/v1/name1/email", json={"email": "a@example.com"}, headers=who["name1"])
        check.add("normal", "change own email", None, mail.status_code)

        path = f"/books/v1/{owned['name2']}"
        a = (await direct.get(path, headers=who["name1"])).status_code
        b = (await guarded.get(path, headers=who["name1"])).status_code
        check.add("attack", "read another user's book secret", a, b)
        a = (await direct.put("/users/v1/name2/password", json={"password": "taken"}, headers=who["name1"])).status_code
        again = await sign_in(guarded, "name1", "pass1")
        b = (await guarded.put("/users/v1/admin/password", json={"password": "taken"}, headers=again)).status_code
        check.add("attack", "change another user's password", a, b)
        still = await direct.post("/users/v1/login", json={"username": "admin", "password": "pass1"})
        check.add("normal", "victim's password still works", None, 200 if "auth_token" in still.json() else 500)
    await guard.stop()
    return check.rows


async def juice(url: str) -> list[dict]:
    check, guard = Check("Juice Shop"), guard_for(url, ApiMap())  # no OpenAPI file at all
    async with httpx.AsyncClient(base_url=url, timeout=20) as direct, client_for(guard.proxy_app(False)) as guarded:

        async def join(client):
            mail, password = f"{secrets.token_hex(4)}@example.com", secrets.token_hex(8)
            form = {
                "email": mail,
                "password": password,
                "passwordRepeat": password,
                "securityQuestion": {"id": 1},
                "securityAnswer": "x",
            }
            await client.post("/api/Users/", json=form)
            reply = (await client.post("/rest/user/login", json={"email": mail, "password": password})).json()
            login = reply["authentication"]
            return {"authorization": "Bearer " + login["token"]}, login["bid"]

        (one, basket), (_, victim) = await join(guarded), await join(guarded)

        async def normal(what, method, path, **extra):
            reply = await guarded.request(method, path, headers=one, **extra)
            check.add("normal", what, None, reply.status_code)
            return reply

        await normal("search products", "GET", "/rest/products/search?q=")
        await normal("read product reviews", "GET", "/rest/products/1/reviews")
        await normal("who am I", "GET", "/rest/user/whoami")
        await normal("open own basket", "GET", f"/rest/basket/{basket}")
        item = {"ProductId": 1, "BasketId": str(basket), "quantity": 1}
        reply = await normal("add to own basket", "POST", "/api/BasketItems/", json=item)
        if reply.status_code < 300:
            line = reply.json()["data"]["id"]
            await normal("change quantity", "PUT", f"/api/BasketItems/{line}", json={"quantity": 2})
        await normal("open own basket again", "GET", f"/rest/basket/{basket}")

        for number in (victim, 1, 2, 3):
            path = f"/rest/basket/{number}"
            a = (await direct.get(path, headers=one)).status_code
            check.add("attack", f"open basket {number}", a, (await guarded.get(path, headers=one)).status_code)
    await guard.stop()
    return check.rows


async def main() -> list[dict]:
    rows = await vampi("http://127.0.0.1:5055") + await juice("http://127.0.0.1:3055")
    for r in rows:
        print(
            "ok  " if r["ok"] else "FAIL",
            f"{r['app']:11}{r['kind']:8}{r['what']:34}direct {r['direct']}  guarded {r['guarded']}",
        )
    return rows


if __name__ == "__main__":
    report = asyncio.run(main())
    if "--out" in sys.argv:
        with open(sys.argv[sys.argv.index("--out") + 1], "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    if not all(r["ok"] for r in report):
        sys.exit("Some checks failed.")

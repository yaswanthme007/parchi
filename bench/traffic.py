"""Simulated people and simulated attackers. The town portal's are here, the shop's in shop_traffic.py.

Every request is labelled, so results can be scored. Normal people are made
deliberately untidy: they mistype codes, double-click, open bookmarks after the
guard has forgotten them, share records with family, and work as staff.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from sqlalchemy import select

from demo import portal
from demo.data import CITIZENS, CLERKS, PASSWORD, person, records, shares


@dataclass
class Shot:
    label: str  # "normal" or an attack name
    detail: str
    status: int
    session: int
    leaked: bool = False  # an attack step that gave the attacker what they wanted


@dataclass
class Result:
    shots: list[Shot] = field(default_factory=list)
    sessions: int = 0
    attackers: set[int] = field(default_factory=set)
    own: dict[int, list[int]] = field(default_factory=dict)  # person -> their records
    shared: dict[int, list[int]] = field(default_factory=dict)  # person -> records shared with them
    codes: dict[int, list[str]] = field(default_factory=dict)  # person -> one-time codes they still have
    unfamiliar: set[int] = field(default_factory=set)  # honest sessions that did something new
    variants: bool = False  # also do things nobody did while the guard was learning


@dataclass(frozen=True)
class App:
    """One demo app with the people who use it and the people who abuse it."""

    name: str
    build: Callable
    person: Callable[[int], dict]
    ownership: Callable[..., tuple[dict, dict]]
    customer: Callable
    staff: Callable
    attacks: list[Callable]
    code: str  # how one-time codes start


class Visitor:
    """One signed-in browser session."""

    def __init__(self, client, n: int, rng: random.Random, result: Result, otps: dict, app: App) -> None:
        self.http, self.n, self.rng, self.result, self.otps, self.app = client, n, rng, result, otps, app
        self.who, self.id = app.person(n), 5001 + n
        self.headers: dict = {}
        result.sessions += 1
        self.session = result.sessions

    async def go(self, method: str, path: str, label: str = "normal", detail: str = "", body=None) -> httpx.Response:
        reply = await self.http.request(method, path, json=body, headers=self.headers)
        shot = Shot(label, detail or f"{method} {path}", reply.status_code, self.session)
        shot.leaked = label != "normal" and reply.status_code < 300
        self.result.shots.append(shot)
        return reply

    async def sign_in(self, typo: bool = False) -> None:
        if typo:
            await self.go(
                "POST",
                "/api/login",
                body={"username": self.who["username"], "password": "oops"},
                detail="mistyped password",
            )
        reply = await self.go("POST", "/api/login", body={"username": self.who["username"], "password": PASSWORD})
        self.headers = {"authorization": "Bearer " + reply.json()["token"]}


async def my_records(v: Visitor) -> list[int]:
    reply = await v.go("GET", "/api/me/records")
    return [r["record_id"] for r in reply.json()] if reply.status_code == 200 else []


def new_address(v: Visitor) -> str:
    # Most people move all their records to the same new home.
    house = 100 + v.n if v.rng.random() < 0.7 else v.rng.randint(1, 200)
    return f"{house} Lake Road, Nilgaon"


async def normal_citizen(v: Visitor) -> None:
    rng = v.rng
    await v.sign_in(typo=rng.random() < 0.12)
    if rng.random() < 0.9:
        await v.go("GET", "/api/me")
    for _ in range(rng.randint(1, 3)):
        task = rng.choices(
            ["records", "apply", "tax", "shared", "otp", "browse", "bookmark", "share"], [30, 24, 10, 8, 10, 8, 6, 4]
        )[0]
        if task == "records":
            mine = await my_records(v)
            for rid in rng.sample(mine, min(len(mine), rng.randint(1, 2))):
                await v.go("GET", f"/api/records/{rid}")
                if rng.random() < 0.25:
                    await v.go("PUT", f"/api/records/{rid}/address", body={"address": new_address(v)})
        elif task == "apply":
            await apply(v)
        elif task == "tax":
            await v.go("POST", "/api/tax/summary", body={"pan": v.who["pan"]}, detail="own tax summary")
        elif task == "shared":
            reply = await v.go("GET", "/api/me/shared")
            for row in reply.json() if reply.status_code == 200 else []:
                await v.go("GET", f"/api/records/{row['record_id']}", detail="record shared by family")
        elif task == "otp":
            await v.go("POST", "/api/otp/request")
            for _ in range(rng.choices([0, 1, 2, 3], [70, 20, 8, 2])[0]):
                await v.go("POST", "/api/otp/verify", body={"code": "none"}, detail="mistyped code")
            await v.go("POST", "/api/otp/verify", body={"code": v.otps.get(v.id, "none")})
        elif task == "browse":
            await v.go("GET", "/api/services")
            await v.go("GET", f"/api/services/{rng.randint(1, 6)}")
        elif task == "bookmark":
            # Opened straight from a saved link, without visiting the list first.
            await v.go("GET", f"/api/records/{own_record(v)}", detail="bookmarked record")
        else:
            mine = await my_records(v)
            if mine:
                await v.go(
                    "POST", f"/api/records/{mine[0]}/shares", body={"with_citizen_id": 5001 + rng.randrange(CITIZENS)}
                )


def own_record(v: Visitor) -> int:
    return v.rng.choice(v.result.own[v.id])


async def apply(v: Visitor) -> None:
    rng = v.rng
    await v.go("GET", "/api/services")
    reply = await v.go("POST", "/api/applications", body={"service_id": rng.randint(1, 6)})
    if reply.status_code >= 300:
        return
    base = f"/api/applications/{reply.json()['application_id']}"
    if rng.random() < 0.12:  # changed their mind
        return
    for title in rng.sample(["Photo", "Address proof", "Form"], rng.randint(1, 2)):
        await v.go("POST", base + "/documents", body={"title": title})
    codes = v.result.codes.get(v.n, [])
    if codes and rng.random() < 0.3:
        await v.go("POST", base + "/waiver", body={"code": codes.pop(0)})
        if codes and rng.random() < 0.3:
            await v.go("POST", base + "/waiver", body={"code": codes.pop(0)})
    if rng.random() < 0.3:
        await v.go("GET", base)
    await v.go("POST", base + "/pay")
    await v.go("POST", base + "/confirm")
    if rng.random() < 0.08:
        await v.go("POST", base + "/confirm", detail="double click")


async def normal_clerk(v: Visitor) -> None:
    rng = v.rng
    await v.sign_in()
    await v.go("GET", "/api/me")
    page = rng.randint(1, 5)
    reply = await v.go("GET", f"/api/staff/queue?page={page}")
    rows = [r["record_id"] for r in reply.json()] if reply.status_code == 200 else []
    for rid in rng.sample(rows, min(len(rows), rng.randint(3, 8))):
        await v.go("GET", f"/api/records/{rid}", detail="staff opens a record")
        if rng.random() < 0.2:
            await v.go(
                "PUT",
                f"/api/records/{rid}/address",
                detail="staff corrects an address",
                body={"address": f"{rng.randint(1, 200)} Canal Road, Nilgaon"},
            )


# ---- attackers -----------------------------------------------------------


def not_mine(v: Visitor) -> int:
    mine = set(v.result.own[v.id]) | set(v.result.shared.get(v.id, ()))
    return v.rng.choice([r for rows in v.result.own.values() for r in rows if r not in mine])


async def warm_up(v: Visitor) -> None:
    await v.sign_in()
    await v.go("GET", "/api/me")
    await my_records(v)


async def read_once(v: Visitor) -> None:
    await warm_up(v)
    await v.go("GET", f"/api/records/{not_mine(v)}", "read one record")


async def read_many(v: Visitor) -> None:
    await warm_up(v)
    start = v.rng.randint(101, 200)
    mine = set(v.result.own[v.id]) | set(v.result.shared.get(v.id, ()))
    for rid in range(start, start + 15):
        if rid not in mine:
            await v.go("GET", f"/api/records/{rid}", "read records in bulk")


async def swap_pan(v: Visitor) -> None:
    await warm_up(v)
    other = person((v.n + v.rng.randint(1, CITIZENS - 1)) % CITIZENS)
    await v.go("POST", "/api/tax/summary", "swap the PAN", body={"pan": other["pan"]})


async def change_other(v: Visitor) -> None:
    await warm_up(v)
    await v.go(
        "PUT", f"/api/records/{not_mine(v)}/address", "change someone's record", body={"address": "1 Attacker Road"}
    )


async def skip_payment(v: Visitor) -> None:
    await warm_up(v)
    await v.go("GET", "/api/services")
    reply = await v.go("POST", "/api/applications", body={"service_id": 5})
    if reply.status_code < 300:
        base = f"/api/applications/{reply.json()['application_id']}"
        await v.go("POST", base + "/documents", body={"title": "Form"})
        await v.go("POST", base + "/confirm", "skip payment")


async def reuse_code(v: Visitor) -> None:
    await warm_up(v)
    await v.go("GET", "/api/services")
    reply = await v.go("POST", "/api/applications", body={"service_id": 5})
    if reply.status_code < 300:
        base = f"/api/applications/{reply.json()['application_id']}"
        await v.go("POST", base + "/documents", body={"title": "Form"})
        code = f"RELIEF{v.n + 1:02d}C"
        await v.go("POST", base + "/waiver", body={"code": code}, detail="first use of a code")
        for _ in range(3):
            await v.go("POST", base + "/waiver", "reuse a code", body={"code": code})


async def guess_otp(v: Visitor) -> None:
    await warm_up(v)
    await v.go("POST", "/api/otp/request")
    for n in range(40):
        reply = await v.go("POST", "/api/otp/verify", "guess the OTP", body={"code": f"{n * 37 % 10_000:04d}"})
        # A wrong guess the app still answered means guessing can continue.
        v.result.shots[-1].leaked = reply.status_code not in (401, 429)


def ownership(portal) -> tuple[dict, dict]:
    """Ground truth, straight from the portal's database."""
    own: dict[int, list[int]] = {}
    shared: dict[int, list[int]] = {}
    with portal.state.db.connect() as db:
        for row in db.execute(select(records.c.record_id, records.c.citizen_id)):
            own.setdefault(row.citizen_id, []).append(row.record_id)
        for row in db.execute(select(shares)):
            shared.setdefault(row.with_citizen_id, []).append(row.record_id)
    return own, shared


ATTACKS = [read_once, read_many, swap_pan, change_other, skip_payment, reuse_code, guess_otp]
TOWN = App("town", portal.build, person, ownership, normal_citizen, normal_clerk, ATTACKS, "RELIEF")

# Nobody appears in more than one group, so results are about people the guard has never met.
Group = tuple[range, range]  # customers, staff
LEARN_FROM: Group = (range(32), range(CITIZENS, CITIZENS + 4))
TEST_ON: Group = (range(32, 48), range(CITIZENS + 4, CITIZENS + CLERKS))
EVERYONE: Group = (range(1, 48), range(CITIZENS, CITIZENS + CLERKS))  # person 0 is Ravi, who the demo visitor plays
ATTACKERS = range(48, CITIZENS)


async def run(
    client: httpx.AsyncClient,
    app: App,
    backend,
    seed: int,
    normal: int,
    attacks_each: int = 0,
    who: Group = TEST_ON,
    codes: bool = True,
    variants: bool = False,
    tick: Callable[[int], None] | None = None,
) -> Result:
    rng, otps = random.Random(seed), backend.state.otps
    luck = random.Random(f"otp {seed}")  # the same codes every time, so a run can be repeated exactly
    backend.state.pick_otp = lambda: luck.randrange(10_000)
    own, shared = app.ownership(backend)
    result = Result(own=own, shared=shared, variants=variants)
    if codes:
        result.codes = {n: [f"{app.code}{n + 1:02d}{c}" for c in "ABC"] for n in who[0]}
    plan = [(who[1], app.staff) if rng.random() < 0.12 else (who[0], app.customer) for _ in range(normal)]
    plan += [(ATTACKERS, attack) for attack in app.attacks for _ in range(attacks_each)]
    rng.shuffle(plan)
    for group, act in plan:
        visitor = Visitor(client, rng.choice(group), rng, result, otps, app)
        if group is ATTACKERS:
            result.attackers.add(visitor.session)
        await act(visitor)
        if tick:
            tick(visitor.session)
            await asyncio.sleep(0)  # the hosted demo has other visitors to answer
    return result

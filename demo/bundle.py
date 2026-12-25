"""The hosted demo: a shop (or the town portal), a guard and a console in one process.

Every visitor gets a private "room" with its own app, guard and event log, so
people trying attacks at the same time never disturb each other.

    /r/{room}/direct/...    the app with nothing in front
    /r/{room}/guarded/...   the same app through Parchi
    /r/{room}/console/...   the console API for that room
"""

from __future__ import annotations

import asyncio
import os
import secrets
import tempfile
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException
from sqlalchemy import select
from starlette.responses import FileResponse, JSONResponse
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp

from bench import traffic
from bench.setup import APPS
from bench.train import watch
from parchi.app import Guard, console_app
from parchi.config import Settings
from parchi.learn import learn_rules, read_traces
from parchi.openapi import ApiMap
from parchi.profile import Profile

from . import shop

MAX_ROOMS = int(os.environ.get("DEMO_ROOMS", "40"))
ROOM_LIFE = 2 * 3600
ROOMS_PER_MINUTE = 30
LESSON = 400  # visits watched when someone presses "Learn"


@dataclass
class Room:
    app: traffic.App
    backend: FastAPI
    guard: Guard
    apps: dict[str, ASGIApp]
    token: str
    used: float = field(default_factory=time.time)
    busy: asyncio.Lock = field(default_factory=asyncio.Lock)
    watched: int = 0  # visits seen so far in the current lesson
    lesson: asyncio.Task | None = None


class Rooms:
    def __init__(self) -> None:
        self._rooms: OrderedDict[str, Room] = OrderedDict()
        self._opened: list[float] = []

    def get(self, name: str) -> Room | None:
        room = self._rooms.get(name)
        if room:
            room.used = time.time()
            self._rooms.move_to_end(name)
        return room

    async def open(self, app: traffic.App) -> tuple[str, Room]:
        now = time.time()
        self._opened = [t for t in self._opened if now - t < 60]
        if len(self._opened) >= ROOMS_PER_MINUTE:
            raise HTTPException(429, "The demo is busy. Try again in a minute.")
        self._opened.append(now)
        old = [n for n, r in self._rooms.items() if now - r.used > ROOM_LIFE]
        while len(self._rooms) - len(old) >= MAX_ROOMS:
            old.append(next(n for n in self._rooms if n not in old))
        for name in old:
            await self._rooms.pop(name).guard.stop()

        backend, token = await asyncio.to_thread(app.build), secrets.token_urlsafe(18)
        settings = Settings(
            upstream="http://app",
            profile_path=f"profile/{app.name}",
            mode="enforce",
            database_url="sqlite://",
            admin_token=token,
            hash_key=secrets.token_hex(16),
        )
        api = ApiMap.from_spec(backend.openapi())
        guard = Guard(settings, transport=httpx.ASGITransport(app=backend), api=api)
        await guard.start()
        apps = {"direct": backend, "guarded": guard.proxy_app(lifespan=False), "console": console_app(guard)}
        name = secrets.token_urlsafe(9)
        self._rooms[name] = Room(app, backend, guard, apps, token)
        return name, self._rooms[name]

    async def close(self) -> None:
        for room in self._rooms.values():
            await room.guard.stop()


rooms = Rooms()
teacher = asyncio.Semaphore(1)  # one lesson at a time on a small server
site = FastAPI(title="Parchi demo", docs_url=None, redoc_url=None, openapi_url=None)


def room_or_404(name: str) -> Room:
    room = rooms.get(name)
    if not room:
        raise HTTPException(410, "This demo session has expired. Reload the page to start a new one.")
    return room


@site.get("/healthz")
def health():
    return {"ok": True}


@site.post("/demo/rooms", status_code=201)
async def open_room(app: Literal["shop", "town"] = "shop"):
    name, room = await rooms.open(APPS[app])
    return {"room": name, "console_token": room.token}


@site.get("/demo/rooms/{name}/slips/{subject}")
def slips(name: str, subject: str):
    """What the guard has written down for one person. Shown on the demo page only."""
    start = f"slip:{subject}:"
    out = []
    for key, (_, value) in list(room_or_404(name).guard.store._data.items()):
        if key.startswith(start):
            kind, _, item = key[len(start) :].partition(":")
            strength, via, *_ = value.split("|")
            out.append({"type": kind, "id": item, "strength": strength, "via": via})
    return [s for s in out if s["type"] != "*"]


@site.get("/demo/rooms/{name}/database/orders/{order_id}")
def order_in_database(name: str, order_id: int):
    """The order as the shop has saved it. Goes around both the guard and the shop's own API."""
    room = room_or_404(name)
    if room.app.name != "shop":
        raise HTTPException(404, "Only the shop has orders.")
    with room.backend.state.db.connect() as db:
        order = db.execute(select(shop.orders).where(shop.orders.c.order_id == order_id)).first()
        paid = db.execute(select(shop.payments.c.amount).where(shop.payments.c.order_id == order_id)).scalar()
    if not order:
        raise HTTPException(404, "No such order.")
    return {k: order._mapping[k] for k in ("order_id", "status", "due", "address")} | {"paid": paid or 0}


@site.post("/demo/rooms/{name}/forget")
async def forget(name: str):
    """Back to day one: only the ownership checks, which need no learning."""
    engine = room_or_404(name).guard.engine
    engine.profile, engine.sequence = Profile(), None
    return lesson(name)


@site.post("/demo/rooms/{name}/learn", status_code=202)
async def learn(name: str):
    """Watches fresh, honest visits to a separate copy of the app, then uses what it learned here."""
    room = room_or_404(name)
    if room.lesson and not room.lesson.done():
        raise HTTPException(409, "It is already watching.")

    async def watch_and_learn() -> None:
        async with teacher:
            with tempfile.TemporaryDirectory() as folder:
                trace = str(Path(folder) / "trace.jsonl")

                def tick(n: int) -> None:
                    room.watched = n

                await watch(room.app, trace, LESSON, seed=secrets.randbelow(10**6), tick=tick)
                rows = read_traces([trace])
        room.guard.engine.profile = await asyncio.to_thread(learn_rules, rows)

    room.watched = 0
    room.lesson = asyncio.create_task(watch_and_learn())
    return lesson(name)


@site.get("/demo/rooms/{name}/lesson")
def lesson(name: str):
    room = room_or_404(name)
    if room.lesson and room.lesson.done() and room.lesson.exception():
        raise HTTPException(500, "Learning stopped early. Try again.")
    p = room.guard.engine.profile
    return {
        "learning": bool(room.lesson and not room.lesson.done()),
        "watched": room.watched,
        "of": LESSON,
        "endpoints": len(room.guard.engine.api.endpoints),
        "requests": p.trained_on.get("requests", 0),
        "order": p.order,
        "once": p.once,
        "failures": p.failures,
        "roles": p.roles,
    }


@site.post("/demo/rooms/{name}/crowd")
async def send_crowd(name: str):
    """Forty honest visits through the guard, to show that they all get through."""
    room = room_or_404(name)
    if room.busy.locked():
        raise HTTPException(409, "Honest visitors are already on their way.")
    async with room.busy:
        transport = httpx.ASGITransport(app=room.apps["guarded"])
        async with httpx.AsyncClient(transport=transport, base_url="http://guard") as client:
            # Ravi (person 0) is not among them. His account may still be locked after the OTP script.
            seed = secrets.randbelow(10**6)
            result = await traffic.run(
                client, room.app, room.backend, seed, normal=40, who=traffic.EVERYONE, codes=False
            )
    stopped = [s for s in result.shots if s.status in (403, 404, 409, 429)]
    return {"visits": result.sessions, "requests": len(result.shots), "stopped": len(stopped)}


class Front:
    """Sends /r/{room}/{part}/... to the right app, and everything else to the site."""

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/r/"):
            parts = scope["path"].split("/", 4)
            room = rooms.get(parts[2]) if len(parts) > 3 else None
            app = room.apps.get(parts[3]) if room else None
            if not app:
                reply = JSONResponse({"detail": "This demo session has expired. Reload the page."}, 410)
                await reply(scope, receive, send)
                return
            prefix = "/".join(parts[:4])
            raw = scope.get("raw_path", scope["path"].encode())
            inner = {
                **scope,
                "path": scope["path"][len(prefix) :] or "/",
                "raw_path": raw[len(prefix) :] or b"/",
                "root_path": "",
            }
            await app(inner, receive, send)
            return
        await site(scope, receive, send)


WEB = Path(os.environ.get("WEB_DIR", "web/dist"))
if WEB.exists():
    site.mount("/assets", StaticFiles(directory=WEB / "assets"))

    @site.get("/{path:path}", include_in_schema=False)
    def page(path: str):
        file = (WEB / path).resolve()
        if path and file.is_file() and WEB.resolve() in file.parents:
            return FileResponse(file)
        return FileResponse(WEB / "index.html")


app = Front()

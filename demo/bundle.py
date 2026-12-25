"""The hosted demo: portal, guard and console in one process.

Every visitor gets a private "room" with its own portal, guard and event log, so
people trying attacks at the same time never disturb each other.

    /r/{room}/direct/...    the portal with nothing in front
    /r/{room}/guarded/...   the same portal through Parchi
    /r/{room}/console/...   the console API for that room
"""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from starlette.responses import FileResponse, JSONResponse
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp

from bench import traffic
from parchi.app import Guard, console_app
from parchi.config import Settings
from parchi.openapi import ApiMap

from .portal import build

MAX_ROOMS = int(os.environ.get("DEMO_ROOMS", "40"))
ROOM_LIFE = 2 * 3600
ROOMS_PER_MINUTE = 30


@dataclass
class Room:
    portal: FastAPI
    guard: Guard
    apps: dict[str, ASGIApp]
    token: str
    used: float = field(default_factory=time.time)
    busy: asyncio.Lock = field(default_factory=asyncio.Lock)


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

    async def open(self) -> tuple[str, Room]:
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

        portal, token = await asyncio.to_thread(build), secrets.token_urlsafe(18)
        settings = Settings(
            upstream="http://portal",
            mode="enforce",
            database_url="sqlite://",
            admin_token=token,
            hash_key=secrets.token_hex(16),
        )
        api = ApiMap.from_spec(portal.openapi())
        guard = Guard(settings, transport=httpx.ASGITransport(app=portal), api=api)
        await guard.start()
        apps = {"direct": portal, "guarded": guard.proxy_app(lifespan=False), "console": console_app(guard)}
        name = secrets.token_urlsafe(9)
        self._rooms[name] = Room(portal, guard, apps, token)
        return name, self._rooms[name]

    async def close(self) -> None:
        for room in self._rooms.values():
            await room.guard.stop()


rooms = Rooms()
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
async def open_room():
    name, room = await rooms.open()
    return {"room": name, "console_token": room.token}


@site.get("/demo/rooms/{name}/slips/{subject}")
def slips(name: str, subject: str):
    """What the guard has written down for one person. Shown on the demo page only."""
    start = f"slip:{subject}:"
    out = []
    for key, (_, value) in list(room_or_404(name).guard.store._data.items()):
        if key.startswith(start):
            kind, _, item = key[len(start) :].partition(":")
            strength, _, via = value.partition("|")
            out.append({"type": kind, "id": item, "strength": strength, "via": via})
    return [s for s in out if s["type"] != "*"]


@site.get("/demo/rooms/{name}/otp/{citizen_id}")
def read_sms(name: str, citizen_id: int):
    """Stands in for the text message a real person would get."""
    return {"code": room_or_404(name).portal.state.otps.get(citizen_id)}


@site.post("/demo/rooms/{name}/crowd")
async def send_crowd(name: str):
    """Forty honest visits through the guard, to show that they all get through."""
    room = room_or_404(name)
    if room.busy.locked():
        raise HTTPException(409, "Honest visitors are already on their way.")
    async with room.busy:
        transport = httpx.ASGITransport(app=room.apps["guarded"])
        async with httpx.AsyncClient(transport=transport, base_url="http://guard") as client:
            # Ravi (person 0) is left out. His account may still be locked after the OTP script.
            result = await traffic.run(client, room.portal, secrets.randbelow(10**6), normal=40, codes=False, skip=0)
    stopped = [s for s in result.shots if s.status in (404, 409, 429)]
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

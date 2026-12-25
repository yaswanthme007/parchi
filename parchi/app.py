"""Wires the guard together: proxy on one app, console on another."""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import time
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

from .config import Mode, Settings, load
from .engine import Engine
from .events import EventLog
from .fixes import suggest
from .openapi import ApiMap
from .profile import Profile
from .proxy import Proxy
from .sequence import SequenceModel
from .store import MemoryStore, RedisStore, Store
from .trace import Tracer

METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


class Guard:
    """Everything one running guard needs."""

    def __init__(
        self, settings: Settings, store: Store | None = None, transport=None, api: ApiMap | None = None
    ) -> None:
        self.settings = settings
        self.store = store or (RedisStore(settings.redis_url) if settings.redis_url else MemoryStore())
        self.log = EventLog(settings.database_url)
        self.engine = Engine(
            settings,
            self.store,
            api or ApiMap.load(settings.openapi),
            Profile.load(settings.profile_path),
            SequenceModel.load(settings.profile_path),
        )
        self.client = httpx.AsyncClient(
            transport=transport,
            timeout=settings.timeout,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=200, max_keepalive_connections=100),
        )
        tracer = Tracer(settings.trace_path, self.engine.identities.digest) if settings.trace_path else None
        self.proxy = Proxy(settings, self.engine, self.log, self.client, tracer)

    async def start(self) -> None:
        self.log.start()

    async def stop(self) -> None:
        await self.log.stop()
        await self.client.aclose()
        if self.proxy.tracer:
            self.proxy.tracer.close()

    @contextlib.asynccontextmanager
    async def running(self, _app=None):
        await self.start()
        try:
            yield
        finally:
            await self.stop()

    def proxy_app(self, lifespan: bool = True) -> Starlette:
        routes = [Route("/{path:path}", self.proxy.handle, methods=METHODS)]
        return Starlette(routes=routes, lifespan=self.running if lifespan else None)


class ModeChange(BaseModel):
    mode: Mode


def console_app(guard: Guard, open_view: bool = False, web: str | None = None) -> FastAPI:
    """The API behind the dashboard. `open_view` lets anyone read; changes always need the token."""
    app = FastAPI(title="Parchi console", version="1.0.0")
    token = guard.settings.admin_token

    def is_admin(authorization: str = Header(default="")) -> bool:
        return bool(token) and secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode())

    def may_view(admin: bool = Depends(is_admin)) -> None:
        if not (open_view or admin):
            raise HTTPException(401, "Enter the console token to continue.")

    def may_change(admin: bool = Depends(is_admin)) -> None:
        if not admin:
            raise HTTPException(401, "Changing this needs the console token.")

    view = [Depends(may_view)]

    @app.get("/api/status", dependencies=view)
    def status():
        times = sorted(guard.proxy.timings)
        profile, model = guard.engine.profile, guard.engine.sequence
        return {
            "mode": guard.engine.mode,
            "endpoints": len(guard.engine.api.endpoints),
            "delay_ms": {
                "p50": round(times[len(times) // 2], 2) if times else None,
                "p95": round(times[int(len(times) * 0.95)], 2) if times else None,
            },
            "sequence_model": bool(model),
            "trained_on": profile.trained_on,
        }

    @app.get("/api/summary", dependencies=view)
    async def summary(hours: float = Query(24, gt=0, le=720)):
        await guard.log.flush()
        return await asyncio.to_thread(guard.log.summary, time.time() - hours * 3600)

    @app.get("/api/events", dependencies=view)
    async def recent(
        limit: int = Query(100, ge=1, le=500),
        kind: str | None = None,
        session: str | None = None,
        before: float | None = None,
        stopped: bool = False,
    ):
        await guard.log.flush()
        actions = ("blocked", "would_block") if stopped else ()
        return await asyncio.to_thread(guard.log.recent, limit, kind, session, before, actions)

    @app.get("/api/findings", dependencies=view)
    async def findings():
        await guard.log.flush()

        def build():
            out = []
            for row in guard.log.leaks():
                latest = next((e for e in guard.log.recent(50, row["kind"]) if e["endpoint"] == row["endpoint"]), None)
                out.append({**row, **suggest(row["endpoint"], row["kind"], latest and latest["evidence"])})
            return out

        return await asyncio.to_thread(build)

    @app.get("/api/learned", dependencies=view)
    def learned():
        p = guard.engine.profile
        return {
            "order": p.order,
            "once": p.once,
            "failures": p.failures,
            "custodians": p.custodians,
            "roles": p.roles,
            "flows": p.flows,
            "public": p.public,
            "free_input": p.free_input,
            "review": p.review,
            "trained_on": p.trained_on,
        }

    @app.get("/api/live", dependencies=view)
    async def live():
        async def feed():
            with guard.log.listen() as queue:
                yield ": connected\n\n"
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), 15)
                        yield f"data: {json.dumps(event)}\n\n"
                    except TimeoutError:
                        yield ": still here\n\n"

        return StreamingResponse(feed(), media_type="text/event-stream", headers={"cache-control": "no-cache"})

    @app.put("/api/mode", dependencies=[Depends(may_change)])
    def set_mode(change: ModeChange):
        guard.engine.mode = change.mode
        return {"mode": guard.engine.mode}

    if web and Path(web).exists():
        app.mount("/", StaticFiles(directory=web, html=True))
    return app


def main() -> None:
    """Run the guard on :8080 and the console on :8090."""
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(prog="parchi", description="Run the Parchi API guard.")
    parser.add_argument("--config", default=None, help="YAML settings file")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--console-port", type=int, default=8090)
    args = parser.parse_args()

    settings = load(args.config)
    if not settings.admin_token:
        settings.admin_token = secrets.token_urlsafe(18)
        print(f"Console token for this run: {settings.admin_token}")
    guard = Guard(settings)

    async def serve() -> None:
        async with guard.running():
            await asyncio.gather(
                *(
                    uvicorn.Server(
                        uvicorn.Config(app, host=args.host, port=port, log_level="warning", lifespan="off")
                    ).serve()
                    for app, port in (
                        (guard.proxy_app(lifespan=False), args.port),
                        (console_app(guard, web="web/dist"), args.console_port),
                    )
                )
            )

    print(f"Guard on http://{args.host}:{args.port} in {settings.mode} mode, console on port {args.console_port}")
    asyncio.run(serve())

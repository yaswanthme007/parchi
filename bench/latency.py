"""How much time the guard adds, over real sockets.

    python -m bench.latency                     # in-process store
    python -m bench.latency --redis redis://... # with Redis

Each request is sent straight to the portal and through the guard, taking turns,
so machine noise hits both the same way.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import socket
import subprocess
import sys
import time

import httpx

from demo.data import PASSWORD, person


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def servers(redis: str | None):
    portal, guard, console = free_port(), free_port(), free_port()
    base = {
        **os.environ,
        "PARCHI_UPSTREAM": f"http://127.0.0.1:{portal}",
        "PARCHI_MODE": "enforce",
        "PARCHI_OPENAPI": f"http://127.0.0.1:{portal}/openapi.json",
        "PARCHI_DATABASE_URL": "sqlite://",
    }
    if redis:
        base["PARCHI_REDIS_URL"] = redis
    run = [sys.executable, "-m"]
    jobs = [
        subprocess.Popen(
            [*run, "uvicorn", "--factory", "demo.portal:create_app", "--port", str(portal), "--log-level", "warning"]
        )
    ]
    try:
        wait_for(portal)
        jobs.append(subprocess.Popen([*run, "parchi", "--port", str(guard), "--console-port", str(console)], env=base))
        wait_for(guard)
        yield f"http://127.0.0.1:{portal}", f"http://127.0.0.1:{guard}"
    finally:
        for job in jobs:
            job.terminate()
            job.wait(10)


def wait_for(port: int) -> None:
    for _ in range(300):
        with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), 1):
            return
        time.sleep(0.1)
    raise SystemExit(f"Nothing answered on port {port}")


async def measure(portal: str, guard: str, rounds: int) -> dict:
    times: dict[str, list[float]] = {"direct": [], "guarded": []}
    async with httpx.AsyncClient(base_url=portal) as a, httpx.AsyncClient(base_url=guard) as b:
        login = {"username": person(0)["username"], "password": PASSWORD}
        who = {"authorization": "Bearer " + (await b.post("/api/login", json=login)).json()["token"]}
        records = [r["record_id"] for r in (await b.get("/api/me/records", headers=who)).json()]
        paths = ["/api/me", "/api/me/records", "/api/services", *(f"/api/records/{r}" for r in records)]
        for i in range(rounds + 30):
            for name, client in (("direct", a), ("guarded", b)) if i % 2 else (("guarded", b), ("direct", a)):
                begin = time.perf_counter()
                reply = await client.get(paths[i % len(paths)], headers=who)
                reply.raise_for_status()
                if i >= 30:  # warm-up
                    times[name].append((time.perf_counter() - begin) * 1000)
    out = {}
    for name, values in times.items():
        values.sort()
        out[name] = {f"p{q}": round(values[int(len(values) * q / 100)], 2) for q in (50, 95, 99)}
    out["added"] = {q: round(out["guarded"][q] - out["direct"][q], 2) for q in ("p50", "p95", "p99")}
    return {"requests": rounds, **out}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--redis")
    parser.add_argument("--rounds", type=int, default=1500)
    args = parser.parse_args()
    with servers(args.redis) as (portal_url, guard_url):
        print(json.dumps(asyncio.run(measure(portal_url, guard_url, args.rounds)), indent=1))

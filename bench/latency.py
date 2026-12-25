"""How much time the guard adds, over real sockets.

    python -m bench.latency                     # in-process store
    python -m bench.latency --redis redis://... # with Redis

Each request is sent straight to the shop and through the guard, taking turns,
so machine noise hits both the same way.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import platform
import socket
import subprocess
import sys
import time

import httpx

from demo.data import PASSWORD
from demo.shop import person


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
        "PARCHI_PROFILE_PATH": "profile/shop",
    }
    if redis:
        base["PARCHI_REDIS_URL"] = redis
    run = [sys.executable, "-m"]
    jobs = [
        subprocess.Popen(
            [*run, "uvicorn", "--factory", "demo.shop:create_app", "--port", str(portal), "--log-level", "warning"]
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


def spread(values: list[float]) -> dict:
    values = sorted(values)
    return {f"p{q}": round(values[int(len(values) * q / 100)], 2) for q in (50, 95, 99)}


def compare(direct: list[float], guarded: list[float]) -> dict:
    out = {"direct": spread(direct), "guarded": spread(guarded)}
    out["added"] = {q: round(out["guarded"][q] - out["direct"][q], 2) for q in ("p50", "p95", "p99")}
    return {"requests": len(guarded), **out}


async def measure(shop: str, guard: str, rounds: int, at_once: int = 16) -> dict:
    async with httpx.AsyncClient(base_url=shop) as a, httpx.AsyncClient(base_url=guard) as b:
        login = {"username": person(0)["username"], "password": PASSWORD}
        who = {"authorization": "Bearer " + (await b.post("/api/login", json=login)).json()["token"]}
        mine = [o["order_id"] for o in (await b.get("/api/me/orders", headers=who)).json()]
        reads = ["/api/me", "/api/me/orders", "/api/products", *(f"/api/orders/{o}" for o in mine)]

        async def timed(client, i: int, write: bool) -> float:
            begin = time.perf_counter()
            if write:
                url = f"/api/orders/{mine[i % len(mine)]}/address"
                reply = await client.put(url, json={"address": f"{i} Lake Road"}, headers=who)
            else:
                reply = await client.get(reads[i % len(reads)], headers=who)
            reply.raise_for_status()
            return (time.perf_counter() - begin) * 1000

        report = {}
        for kind, write, n in (("reads", False, rounds), ("writes", True, rounds // 2)):
            times: dict[str, list[float]] = {"direct": [], "guarded": []}
            for i in range(n + 30):
                for name, client in (("direct", a), ("guarded", b)) if i % 2 else (("guarded", b), ("direct", a)):
                    took = await timed(client, i, write)
                    if i >= 30:  # warm-up
                        times[name].append(took)
            report[kind] = compare(**times)

        # Many requests in flight: how much one guard process can carry.
        load = {}
        for name, client in (("direct", a), ("guarded", b)):
            begin, todo = time.perf_counter(), iter(range(rounds))

            async def worker(client=client, todo=todo):
                for i in todo:
                    await timed(client, i, False)

            await asyncio.gather(*(worker() for _ in range(at_once)))
            load[name] = round(rounds / (time.perf_counter() - begin))
        report["load"] = {"at_once": at_once, "requests_per_second": load}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--redis")
    parser.add_argument("--rounds", type=int, default=1500)
    parser.add_argument("--out")
    args = parser.parse_args()
    with servers(args.redis) as (shop_url, guard_url):
        report = asyncio.run(measure(shop_url, guard_url, args.rounds))
    report = {
        "store": "redis" if args.redis else "memory",
        "machine": f"{platform.system()}, {os.cpu_count()} cores",
        **report,
    }
    print(json.dumps(report, indent=1))
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, indent=2)

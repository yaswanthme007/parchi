"""Watches normal traffic in observe mode, then learns from it. Seed 1 is used here only."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from bench import traffic
from bench.setup import client_for, make
from parchi.learn import learn

TRACE = "traces/portal.jsonl"


async def watch(sessions: int) -> None:
    Path(TRACE).unlink(missing_ok=True)  # noqa: ASYNC240
    portal, guard = make("observe", profile="none", trace_path=TRACE)
    traffic.map_owners(portal)
    async with client_for(guard.proxy_app(lifespan=False)) as client:
        await traffic.run(client, portal.state.otps, seed=1, normal=sessions)
    await guard.stop()


if __name__ == "__main__":
    began = time.time()
    asyncio.run(watch(int(sys.argv[1]) if len(sys.argv) > 1 else 900))
    print(f"watched in {time.time() - began:.0f}s")
    profile = learn([TRACE], "profile")
    print(json.dumps({k: v for k, v in profile.__dict__.items() if not k.endswith(("_set", "_by"))}, indent=1))
    print(f"done in {time.time() - began:.0f}s")

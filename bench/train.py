"""Watches normal traffic in observe mode, then learns from it. Seed 1 and the first 32 people are used here only.

python -m bench.train shop
python -m bench.train town
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from bench import traffic
from bench.setup import APPS, client_for, make
from parchi.learn import learn


async def watch(app: traffic.App, trace: str, sessions: int, attacks_each: int = 0, seed: int = 1, tick=None) -> None:
    """Starts from an empty profile and writes down what happens."""
    Path(trace).unlink(missing_ok=True)  # noqa: ASYNC240
    backend, guard = make(app, "observe", profile="none", trace_path=trace)
    async with client_for(guard.proxy_app(lifespan=False)) as client:
        await traffic.run(client, app, backend, seed, sessions, attacks_each, traffic.LEARN_FROM, tick=tick)
    await guard.stop()


if __name__ == "__main__":
    name, sessions, began = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 900, time.time()
    trace = f"traces/{name}.jsonl"
    asyncio.run(watch(APPS[name], trace, sessions))
    print(f"watched in {time.time() - began:.0f}s")
    profile = learn([trace], f"profile/{name}")
    print(json.dumps({k: v for k, v in profile.__dict__.items() if not k.endswith(("_set", "_by"))}, indent=1))
    print(f"done in {time.time() - began:.0f}s")

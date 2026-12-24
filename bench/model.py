"""Two questions about the learning.

1. How much does the GRU see on its own, with every other check switched off?
2. What happens when attacks were already going on while the guard was learning?
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from collections import defaultdict
from pathlib import Path

from bench import traffic
from bench.setup import client_for, make
from parchi.learn import learn_rules, read_traces
from parchi.profile import Profile


async def gru_alone(seed: int = 201) -> dict:
    portal, guard = make("shadow")
    guard.engine.profile = Profile()
    flagged: set[str] = set()
    original = guard.log.add
    guard.log.add = lambda e: (flagged.add(e.session) if e.kind == "odd_sequence" else None, original(e))
    of: dict[int, str] = {}

    class Watch(traffic.Visitor):
        async def sign_in(self, typo=False):
            await super().sign_in(typo)
            from parchi.identity import caller_from_token

            of[self.session] = caller_from_token(self.headers["authorization"][7:]).session

    plain, traffic.Visitor = traffic.Visitor, Watch
    try:
        async with client_for(guard.proxy_app(lifespan=False)) as client:
            result = await traffic.run(client, portal, seed, normal=150, attacks_each=10)
    finally:
        traffic.Visitor = plain
    await guard.stop()
    label = {s.session: s.label for s in result.shots if s.label != "normal"}
    seen: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for session, token in of.items():
        row = seen[label.get(session, "honest")]
        row[0] += token in flagged
        row[1] += 1
    return {name: {"flagged": a, "sessions": b} for name, (a, b) in seen.items()}


async def poisoned(share: float, normal: int = 280) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        trace = str(Path(folder) / "t.jsonl")
        portal, guard = make("observe", profile="none", trace_path=trace)
        each = round(normal * share / (1 - share) / len(traffic.ATTACKS))
        async with client_for(guard.proxy_app(lifespan=False)) as client:
            await traffic.run(client, portal, 1, normal, each)
        await guard.stop()
        p = learn_rules(read_traces([trace]))
    order = {r["endpoint"].rsplit("/", 1)[-1]: [n.rsplit("/", 1)[-1] for n in r["needs"]] for r in p.order}
    return {
        "attack_sessions": each * len(traffic.ATTACKS),
        "honest_sessions": normal,
        "pay_before_confirm": "pay" in order.get("confirm", []),
        "one_use_codes": any("waiver" in r["endpoint"] for r in p.once),
        "otp_limit": next((r["limit"] for r in p.failures if "otp" in r["endpoint"]), None),
        "sent_to_review": [f"{r['kind']} {r['endpoint'].rsplit('/', 1)[-1]}" for r in p.review],
        "wrong_custodians": [c for c in p.custodians if c.startswith("citizen")],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("part", choices=["gru", "clean", "poisoned"])
    args = parser.parse_args()
    jobs = {"gru": gru_alone, "clean": lambda: poisoned(0), "poisoned": lambda: poisoned(0.05)}
    print(json.dumps(asyncio.run(jobs[args.part]()), indent=1))

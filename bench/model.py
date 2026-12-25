"""Two questions about the learning.

1. How much does the sequence model see on its own, with every other check ignored?
   Once with endpoint names alone, and once when each step also says how the ID was obtained.
2. What happens when attacks were already going on while the guard was learning?

    python -m bench.train shop && python -m bench.model gru
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from collections import defaultdict
from pathlib import Path

from bench import traffic
from bench.setup import APPS, client_for, make
from bench.train import watch
from parchi.identity import caller_from_token
from parchi.learn import learn_rules, read_traces, train_sequence
from parchi.profile import Profile
from parchi.sequence import SequenceModel

SHOP = APPS["shop"]


async def alone(model: SequenceModel, seed: int) -> dict:
    """Which sessions the model flags in shadow mode, where nothing is stopped."""
    backend, guard = make(SHOP, "shadow", profile="none")
    # Only the free-text fields are kept from the rules, because they decide how a step is written down.
    guard.engine.profile = Profile(free_input=Profile.load("profile/shop").free_input)
    guard.engine.sequence = model
    flagged: set[str] = set()

    def note(event) -> None:
        if event.kind == "odd_sequence" or event.evidence.get("model", {}).get("agrees"):
            flagged.add(event.session)

    guard.log.add = note
    of: dict[int, str] = {}

    class Watched(traffic.Visitor):
        async def sign_in(self, typo=False):
            await super().sign_in(typo)
            of[self.session] = caller_from_token(self.headers["authorization"][7:]).session

    plain, traffic.Visitor = traffic.Visitor, Watched
    try:
        async with client_for(guard.proxy_app(lifespan=False)) as client:
            result = await traffic.run(client, SHOP, backend, seed, 150, 10, variants=True)
    finally:
        traffic.Visitor = plain
    await guard.stop()
    label = {s.session: s.label for s in result.shots if s.label != "normal"}
    seen: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for session, token in of.items():
        new = session in result.unfamiliar
        row = seen[label.get(session, "honest, doing something new" if new else "honest")]
        row[0] += token in flagged
        row[1] += 1
    return {name: {"flagged": a, "sessions": b} for name, (a, b) in sorted(seen.items())}


def gru(seed: int = 201) -> dict:
    rows, free = read_traces(["traces/shop.jsonl"]), Profile.load("profile/shop").free_set
    out = {}
    for name, evidence in (("endpoints only", False), ("with relationship evidence", True)):
        arrays, _ = train_sequence(rows, free=free, evidence=evidence)
        out[name] = asyncio.run(alone(SequenceModel(arrays), seed))
    return out


def polluted(share: float, normal: int = 450) -> dict:
    """Learn from traffic where this share of the sessions are attacks."""
    each = round(normal * share / (1 - share) / len(SHOP.attacks))
    with tempfile.TemporaryDirectory() as folder:
        trace = str(Path(folder) / "t.jsonl")
        asyncio.run(watch(SHOP, trace, normal, each))
        p = learn_rules(read_traces([trace]))
    order = {r["endpoint"].rsplit("/", 1)[-1]: [n.rsplit("/", 1)[-1] for n in r["needs"]] for r in p.order}
    return {
        "attack_sessions": each * len(SHOP.attacks),
        "honest_sessions": normal,
        "enforced": {
            "pay before confirm": "pay" in order.get("confirm", []),
            "coupons work once": any("coupon" in r["endpoint"] for r in p.once),
            "refund for support only": any("refund" in r["endpoint"] for r in p.roles),
            "otp limit": next((r["limit"] for r in p.failures if "otp" in r["endpoint"]), None),
        },
        "sent_to_a_person": [f"{r['kind']} {r['endpoint'].rsplit('/', 1)[-1]} {r.get('share', '')}" for r in p.review],
        "customers_wrongly_trusted": [c for c in p.custodians if c.startswith("customer")],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("part", choices=["gru", "clean", "polluted"])
    parser.add_argument("--out")
    args = parser.parse_args()
    report = {"gru": gru, "clean": lambda: polluted(0), "polluted": lambda: polluted(0.05)}[args.part]()
    print(json.dumps(report, indent=1))
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

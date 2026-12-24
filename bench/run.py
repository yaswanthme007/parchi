"""Scores the guard on traffic it has never seen, next to simpler defences.

python -m bench.run            # seeds 101-103, about a minute
python -m bench.run --quick    # one small seed, for CI
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter, defaultdict

from bench import traffic
from bench.setup import client_for, make
from parchi.profile import Profile

SEEDS = (201, 202, 203)  # training used seed 1; 101-103 were used while fixing bugs
OTP_ALLOWANCE = 10  # a guessing run counts as stopped if it got at most this many answers (0.1% of all codes)


class RateLimit:
    """What many APIs have today: so many requests a minute per token."""

    def __init__(self, app, limit: int = 60) -> None:
        self.app, self.limit, self.hits = app, limit, Counter()

    async def __call__(self, scope, receive, send):
        token = dict(scope["headers"]).get(b"authorization", b"anon")
        key = (token, int(time.time() // 60))
        self.hits[key] += 1
        if token != b"anon" and self.hits[key] > self.limit:
            await send({"type": "http.response.start", "status": 429, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})
            return
        await self.app(scope, receive, send)


def variant(name: str):
    portal, guard = make("enforce", profile="none" if name == "No training" else "profile")
    if name == "Slips only":  # the same guard without its second look at the reply

        async def refuse(call):
            if call.unproven:
                await guard.engine._refuse(call, "foreign_read", call.unproven[0], 404, "No slip.", {})
                return False
            return True

        guard.engine._check_reply = refuse
        guard.engine.api.reader_of = lambda kind: None
    if name in ("No guard", "Rate limit only"):
        app = RateLimit(portal) if name == "Rate limit only" else portal
    else:
        app = guard.proxy_app(lifespan=False)
    return portal, guard, app


async def score(name: str, seeds, normal: int, each: int) -> dict:
    tried, leaked = Counter(), Counter()
    attacks, won = Counter(), Counter()
    blocked, total, sessions, hurt = Counter(), 0, 0, 0
    waits: list[float] = []
    for seed in seeds:
        portal, guard, app = variant(name)
        async with client_for(app) as client:
            result = await traffic.run(client, portal, seed, normal, each)
        await guard.stop()
        waits += guard.proxy.timings
        by_session = defaultdict(list)
        for shot in result.shots:
            by_session[shot.session].append(shot)
            if shot.label != "normal":
                tried[shot.label] += 1
                leaked[shot.label] += shot.leaked
        for shots in by_session.values():
            if shots[0].session in result.attackers:
                label = next((s.label for s in shots if s.label != "normal"), None)
                if not label:  # stopped before the attack itself
                    continue
                through = sum(s.leaked for s in shots)
                attacks[label] += 1
                won[label] += through > (OTP_ALLOWANCE if label == "guess the OTP" else 0)
                continue
            sessions += 1
            total += len(shots)
            # 401 for a mistyped password and 422 for a mistyped code are the portal's own answers.
            wrong = [
                s for s in shots if s.status in (404, 409, 429) or (s.status == 401 and "password" not in s.detail)
            ]
            hurt += bool(wrong)
            blocked.update(s.detail for s in wrong)
    return {
        "name": name,
        "attacks": sum(attacks.values()),
        "attacks_stopped": 1 - sum(won.values()) / sum(attacks.values()),
        "by_attack": {
            a: {"attacks": attacks[a], "succeeded": won[a], "requests": tried[a], "requests_answered": leaked[a]}
            for a in attacks
        },
        "normal_requests": total,
        "false_blocks": sum(blocked.values()),
        "false_block_rate": sum(blocked.values()) / total,
        "normal_sessions": sessions,
        "sessions_hurt": hurt,
        "false_block_reasons": dict(blocked.most_common(5)),
    }


async def main(quick: bool, only: str | None) -> dict:
    if not Profile.load("profile").order:
        raise SystemExit("Train first: python -m bench.train")
    names = [only] if only else ["No guard", "Rate limit only", "Slips only", "No training", "Parchi"]
    seeds, normal, each = ((101,), 60, 3) if quick else (SEEDS, 150, 10)
    return {
        "seeds": seeds,
        "normal_sessions_per_seed": normal,
        "attack_sessions_per_type_per_seed": each,
        "variants": [await score(n, seeds, normal, each) for n in names],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--only")
    parser.add_argument("--out")
    args = parser.parse_args()
    began = time.time()
    report = asyncio.run(main(args.quick, args.only))
    for v in report["variants"]:
        print(
            f"{v['name']:16} attacks stopped {v['attacks_stopped']:7.1%}"
            f"   false blocks {v['false_blocks']}/{v['normal_requests']} ({v['false_block_rate']:.2%})"
            f"   sessions hurt {v['sessions_hurt']}/{v['normal_sessions']}"
        )
        print("  succeeded:", {k: f"{a['succeeded']}/{a['attacks']}" for k, a in v["by_attack"].items()})
        if v["false_block_reasons"]:
            print("  false blocks:", v["false_block_reasons"])
    print(f"{time.time() - began:.0f}s")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)

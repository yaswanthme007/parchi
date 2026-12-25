"""Scores the guard on people it has never met, next to simpler defences.

python -m bench.run --out docs/results/benchmark.json   # both apps, about a minute
python -m bench.run --quick                             # one small seed of the shop, for CI
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor

from bench import traffic
from bench.setup import APPS, client_for, make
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


VARIANTS = {
    "No guard": "The app on its own",
    "Rate limit only": "60 requests a minute per person",
    "Learned steps only": "Order, one-time codes, limits and roles, but nothing about who owns what",
    "Ownership only": "Slips and reply checks on day one, before any learning",
    "No reply check": "Everything except looking at whose data is in the reply",
    "Parchi": "Everything together",
}


def variant(app: traffic.App, name: str):
    backend, guard = make(app, profile="none" if name == "Ownership only" else None)
    if name == "Learned steps only":

        async def ignore(call):
            call.unproven, call.listed, call.seen, call.held, call.slips = [], [], [], [], []

        guard.engine._sort_refs = ignore
    if name == "No reply check":

        async def refuse(call, body, look):
            if call.unproven:
                await guard.engine._refuse(call, "foreign_read", call.unproven[0], 404, "No slip.", {})
                return False
            return True

        guard.engine._check_reply = refuse
        guard.engine.api.reader_of = lambda kind: None
    if name in ("No guard", "Rate limit only"):
        front = RateLimit(backend) if name == "Rate limit only" else backend
    else:
        front = guard.proxy_app(lifespan=False)
    return backend, guard, front


async def score(app: traffic.App, name: str, seeds, normal: int, each: int) -> dict:
    tried, leaked = Counter(), Counter()
    attacks, won = Counter(), Counter()
    blocked, total, sessions, hurt = Counter(), 0, 0, 0
    for seed in seeds:
        backend, guard, front = variant(app, name)
        async with client_for(front) as client:
            result = await traffic.run(client, app, backend, seed, normal, each, variants=True)
        await guard.stop()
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
                s for s in shots if s.status in (403, 404, 409, 429) or (s.status == 401 and "password" not in s.detail)
            ]
            hurt += bool(wrong)
            blocked.update(s.detail for s in wrong)
    return {
        "name": name,
        "about": VARIANTS[name],
        "attacks": sum(attacks.values()),
        "attack_requests": sum(tried.values()),
        # Every request that gave the attacker something, even in attacks that were stopped later.
        "attack_requests_answered": sum(leaked.values()),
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


def job(app: str, name: str, seeds, normal: int, each: int) -> dict:
    return asyncio.run(score(APPS[app], name, seeds, normal, each))


def main(quick: bool, only: str | None) -> dict:
    apps = ["shop"] if quick else list(APPS)
    if not all(Profile.load(f"profile/{app}").order for app in apps):
        raise SystemExit("Train first: python -m bench.train shop")
    names = [only] if only else list(VARIANTS)
    seeds, normal, each = ((101,), 60, 3) if quick else (SEEDS, 150, 10)
    report = {
        "seeds": seeds,
        "normal_sessions_per_seed": normal,
        "attack_sessions_per_type_per_seed": each,
        "people_learned_from": len(traffic.LEARN_FROM[0]) + len(traffic.LEARN_FROM[1]),
        "people_tested_on": len(traffic.TEST_ON[0]) + len(traffic.TEST_ON[1]),
        "rate_limit_per_minute": 60,
        "apps": {},
    }
    with ProcessPoolExecutor(4) as pool:
        waiting = {(app, n): pool.submit(job, app, n, seeds, normal, each) for app in apps for n in names}
        for app in apps:
            report["apps"][app] = [waiting[(app, n)].result() for n in names]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--only")
    parser.add_argument("--out")
    args = parser.parse_args()
    began = time.time()
    report = main(args.quick, args.only)
    for app, variants in report["apps"].items():
        print(f"\n{app}")
        for v in variants:
            print(
                f"{v['name']:19} attacks stopped {v['attacks_stopped']:7.1%} of {v['attacks']}"
                f"   false blocks {v['false_blocks']}/{v['normal_requests']} ({v['false_block_rate']:.2%})"
                f"   sessions hurt {v['sessions_hurt']}/{v['normal_sessions']}"
            )
            through = {k: f"{a['succeeded']}/{a['attacks']}" for k, a in v["by_attack"].items() if a["succeeded"]}
            print("  got through:", through)
            if v["false_block_reasons"]:
                print("  false blocks:", v["false_block_reasons"])
    print(f"\n{time.time() - began:.0f}s")
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, indent=2)
    # Fails loudly in CI if a change ever lets an attack through.
    if any(v["name"] == "Parchi" and v["attacks_stopped"] < 1 for vs in report["apps"].values() for v in vs):
        raise SystemExit("An attack got through.")

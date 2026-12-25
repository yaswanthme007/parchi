"""Learns what normal looks like from observe-mode traces.

    python -m parchi.learn traces/portal.jsonl --out profile

Writes rules.json (readable, editable) and sequence.npz (the GRU). Needs PyTorch,
which the running guard does not.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .profile import Profile
from .sequence import step_name

MIN_PEOPLE = 3
MIN_CALLS = 20
ALWAYS = 0.995
NEARLY = 0.9  # between this and ALWAYS, either honest exceptions exist or attacks were in the traffic
MOST_TRIES = 10  # no learned limit goes above this, whatever the traffic looked like


def read_traces(paths: list[str]) -> list[dict]:
    rows = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            rows += [json.loads(line) for line in f if line.strip()]
    return rows


def ok(row: dict) -> bool:
    return 200 <= row["status"] < 300


def learn_rules(rows: list[dict]) -> Profile:
    calls: dict[tuple, dict] = defaultdict(lambda: {"n": 0, "others": 0, "people": set()})
    replies: dict[str, dict] = defaultdict(lambda: {"n": 0, "blank": 0, "readers": defaultdict(set)})
    typed: dict[str, dict] = defaultdict(lambda: {"n": 0, "none": 0, "people": set()})
    for row in rows:
        if not ok(row) or not row["refs"]:
            continue
        c = calls[(row["role"], row["endpoint"])]
        c["n"] += 1
        c["people"].add(row["who"])
        c["others"] += row["reply"] == "foreign" or any(r["slip"] == "listed" for r in row["refs"])
        if not row["write"]:
            e = replies[row["endpoint"]]
            e["n"] += 1
            e["blank"] += row["reply"] in ("none", None)
            for r in row["refs"]:
                e["readers"][r["id"]].add(row["who"])
        for r in row["refs"]:
            if not r["spot"].startswith("path."):
                t = typed[f"{row['endpoint']}|{r['spot']}"]
                t["n"] += 1
                t["none"] += r["slip"] == "none"
                t["people"].add(row["who"])

    custodians = sorted(
        f"{role}|{endpoint}"
        for (role, endpoint), c in calls.items()
        if c["n"] >= MIN_CALLS and len(c["people"]) >= MIN_PEOPLE and c["others"] / c["n"] >= 0.5
    )
    # Public means: names nobody, and many different people open the same object.
    public = sorted(
        endpoint
        for endpoint, e in replies.items()
        if e["n"] >= MIN_CALLS
        and e["blank"] / e["n"] >= 0.95
        and np.mean([len(people) for people in e["readers"].values()]) >= MIN_PEOPLE
    )
    free = sorted(
        spot
        for spot, t in typed.items()
        if t["n"] >= MIN_PEOPLE and len(t["people"]) >= MIN_PEOPLE and t["none"] / t["n"] >= 0.5
    )
    profile = Profile(custodians=custodians, public=public, free_input=free)
    profile.order = learn_order(rows, profile.review)
    profile.once = learn_once(rows, set(free), profile.review)
    profile.failures = learn_failures(rows, profile.review)
    profile.roles = learn_roles(rows, profile.review)
    profile.flows = learn_flows(rows)
    profile.trained_on = {
        "requests": len(rows),
        "sessions": len({r["session"] for r in rows}),
        "people": len({r["who"] for r in rows}),
    }
    profile.index()  # ready to use at once, without saving and loading
    return profile


def learn_order(rows: list[dict], review: list[dict] | None = None) -> list[dict]:
    """Steps that always came first for the same object."""
    done: dict[tuple, set] = defaultdict(set)
    total: Counter = Counter()
    before: dict[tuple, Counter] = defaultdict(Counter)
    for row in rows:
        if not row["write"] or not ok(row):
            continue
        for ref in row["refs"]:
            key = (ref["type"], ref["id"])
            target = (row["endpoint"], ref["type"])
            total[target] += 1
            before[target].update(done[key] - {row["endpoint"]})
            done[key].add(row["endpoint"])
    rules = []
    for (endpoint, kind), n in total.items():
        if n < MIN_CALLS:
            continue
        needs = [step for step, k in before[(endpoint, kind)].most_common() if k / n >= ALWAYS]
        for step, k in before[(endpoint, kind)].items():
            if review is not None and NEARLY <= k / n < ALWAYS:
                share = round(k / n, 3)
                review.append({"kind": "order", "endpoint": endpoint, "needs": step, "share": share, "seen": n})
        if needs:
            # Latest step last seen is the most useful to name first.
            needs.sort(key=lambda s: -len(before.get((s, kind), ())))
            rules.append({"endpoint": endpoint, "object": kind, "needs": needs, "seen": n})
    return rules


def learn_once(rows: list[dict], free: set[str], review: list[dict] | None = None) -> list[dict]:
    """Body values that people had many chances to repeat, and never did."""
    used: dict[tuple, Counter] = defaultdict(Counter)
    for row in rows:
        if row["write"] and ok(row):
            for name, value in row["body"].items():
                used[(row["endpoint"], name, row["who"])][value] += 1
    chances: Counter = Counter()
    repeats: Counter = Counter()
    for (endpoint, name, _), values in used.items():
        n = sum(values.values())
        chances[(endpoint, name)] += n - 1
        repeats[(endpoint, name)] += n - len(values)
    if review is not None:
        for (endpoint, name), n in sorted(chances.items()):
            fresh = round(1 - repeats[(endpoint, name)] / n, 3) if n else 0
            if n >= MIN_CALLS and NEARLY <= fresh < 1 and f"{endpoint}|body.{name}" not in free:
                review.append(
                    {"kind": "once", "endpoint": endpoint, "field": f"body.{name}", "share": fresh, "seen": n}
                )
    return [
        {"endpoint": endpoint, "field": f"body.{name}", "seen": chances[(endpoint, name)]}
        for endpoint, name in sorted(chances)
        if chances[(endpoint, name)] >= MIN_CALLS
        and repeats[(endpoint, name)] == 0
        and f"{endpoint}|body.{name}" not in free
    ]


def learn_failures(rows: list[dict], review: list[dict] | None = None) -> list[dict]:
    """How many wrong tries normal people make before they succeed or stop."""
    streak: Counter = Counter()
    worst: Counter = Counter()
    failed: Counter = Counter()
    last: dict[tuple, float] = {}
    for row in rows:
        if not row["write"] or row["role"] == "visitor":
            continue
        key = (row["endpoint"], row["who"])
        if ok(row) or row["t"] - last.get(key, 0) > 600:
            streak[key] = 0
        last[key] = row["t"]
        if 400 <= row["status"] < 500 and row["status"] != 401:
            streak[key] += 1
            failed[row["endpoint"]] += 1
            worst[row["endpoint"]] = max(worst[row["endpoint"]], streak[key])
    if review is not None:
        for e, n in sorted(failed.items()):
            if n >= 5 and 2 * worst[e] + 1 > MOST_TRIES:
                review.append({"kind": "failures", "endpoint": e, "worst": worst[e], "limit": MOST_TRIES, "seen": n})
    return [
        {"endpoint": e, "limit": min(MOST_TRIES, max(5, 2 * worst[e] + 1)), "seen": n}
        for e, n in sorted(failed.items())
        if n >= 5
    ]


def learn_roles(rows: list[dict], review: list[dict] | None = None) -> list[dict]:
    """Endpoints that only a small group of accounts ever used, while everyone else had the chance."""
    sessions: dict[str, set] = defaultdict(set)
    people: dict[str, set] = defaultdict(set)
    used: dict[str, Counter] = defaultdict(Counter)
    users: dict[tuple, set] = defaultdict(set)
    for row in rows:
        if row["role"] == "visitor":
            continue
        sessions[row["role"]].add(row["session"])
        people[row["role"]].add(row["who"])
        if ok(row):
            used[row["endpoint"]][row["role"]] += 1
            users[(row["endpoint"], row["role"])].add(row["who"])
    rules = []
    for endpoint, by_role in sorted(used.items()):
        n = sum(by_role.values())
        rare = {role for role, k in by_role.items() if k / n <= 1 - NEARLY}
        allowed = sorted(set(by_role) - rare)
        others = [role for role in people if role not in allowed]
        if n < MIN_CALLS or not others or sum(len(users[(endpoint, r)]) for r in allowed) < MIN_PEOPLE:
            continue
        # Silence means something only if many others were around, and there were more of them.
        if sum(len(sessions[r]) for r in others) < 100:
            continue
        if sum(len(people[r]) for r in others) <= sum(len(people[r]) for r in allowed):
            continue
        if not rare:
            rules.append({"endpoint": endpoint, "roles": allowed, "seen": n})
        elif review is not None:
            share = round(sum(by_role[r] for r in allowed) / n, 3)
            review.append({"kind": "role", "endpoint": endpoint, "roles": allowed, "share": share, "seen": n})
    return rules


def learn_flows(rows: list[dict], top: int = 6) -> list[dict]:
    """What each kind of user usually does next. Shown in the console, not enforced."""
    after: dict[tuple, Counter] = defaultdict(Counter)
    last: dict[str, str] = {}
    for row in rows:
        if row["role"] == "visitor" or not ok(row):
            continue
        before = last.get(row["session"])
        if before and before != row["endpoint"]:
            after[(row["role"], before)][row["endpoint"]] += 1
        last[row["session"]] = row["endpoint"]
    by_role: dict[str, list[dict]] = defaultdict(list)
    for (role, before), nexts in after.items():
        n = sum(nexts.values())
        step, k = nexts.most_common(1)[0]
        if n >= MIN_CALLS:
            by_role[role].append({"role": role, "from": before, "to": step, "share": round(k / n, 3), "seen": n})
    return [flow for role in sorted(by_role) for flow in sorted(by_role[role], key=lambda f: -f["share"])[:top]]


def sessions_of(rows: list[dict], free: set[str] = frozenset(), evidence: bool = True) -> list[list[str]]:
    grouped: dict[str, list[str]] = {}
    for row in rows:
        if row["role"] == "visitor":
            continue
        steps = grouped.setdefault(row["session"], ["role:" + row["role"]])
        slips = [r["slip"] for r in row["refs"] if f"{row['endpoint']}|{r['spot']}" not in free]
        steps.append(step_name(row["endpoint"], ok(row), row["write"], slips, row["reply"], evidence))
    return [s for s in grouped.values() if len(s) > 2]


def train_sequence(
    rows: list[dict], epochs: int = 60, seed: int = 7, free: set[str] = frozenset(), evidence: bool = True
) -> tuple[dict, dict]:
    """Predict each next step from the ones before it. No labels: the traffic itself is the answer key."""
    import torch
    from torch import nn

    torch.manual_seed(seed)
    torch.set_num_threads(4)
    sessions = sessions_of(rows, free, evidence)
    order = np.random.default_rng(seed).permutation(len(sessions))
    held = [sessions[i] for i in order[: len(sessions) // 5]]
    train = [sessions[i] for i in order[len(sessions) // 5 :]]
    names = ["<unknown>"] + sorted({s for session in train for s in session})
    index = {name: i for i, name in enumerate(names)}

    def batch(items: list[list[str]]):
        width = max(map(len, items))
        x = torch.full((len(items), width), -1)
        for i, item in enumerate(items):
            x[i, : len(item)] = torch.tensor([index.get(s, 0) for s in item])
        return x

    embed, gru, out = nn.Embedding(len(names), 16), nn.GRU(16, 32, batch_first=True), nn.Linear(32, len(names))
    params = [*embed.parameters(), *gru.parameters(), *out.parameters()]
    optimiser = torch.optim.Adam(params, lr=1e-2, weight_decay=1e-5)

    def losses(x):
        hidden, _ = gru(embed(x[:, :-1].clamp(min=0)))
        return nn.functional.cross_entropy(out(hidden).transpose(1, 2), x[:, 1:], ignore_index=-1, reduction="none")

    data = batch(train)
    for _ in range(epochs):
        for part in torch.randperm(len(data)).split(64):
            x = data[part]
            loss = losses(x).sum() / (x[:, 1:] >= 0).sum()
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()

    with torch.no_grad():
        x = batch(held)
        scores = losses(x)[x[:, 1:] > 0].numpy()
    arrays = {
        "vocab": np.array(names),
        "evidence": np.bool_(evidence),
        # Loud enough to matter: about one normal step in a thousand goes above this.
        "threshold": np.float64(np.quantile(scores, 0.999)),
        "embed": embed.weight.detach().numpy(),
        "w_input": gru.weight_ih_l0.detach().numpy(),
        "w_hidden": gru.weight_hh_l0.detach().numpy(),
        "b_input": gru.bias_ih_l0.detach().numpy(),
        "b_hidden": gru.bias_hh_l0.detach().numpy(),
        "w_out": out.weight.detach().numpy(),
        "b_out": out.bias.detach().numpy(),
    }
    report = {
        "steps_known": len(names) - 1,
        "held_out_loss": round(float(scores.mean()), 3),
        "held_out_sessions": len(held),
        "threshold": round(float(arrays["threshold"]), 2),
    }
    return arrays, report


def learn(paths: list[str], out: str) -> Profile:
    rows = read_traces(paths)
    profile = learn_rules(rows)
    arrays, report = train_sequence(rows, free=profile.free_set)
    profile.trained_on["sequence"] = report
    profile.save(out)
    np.savez_compressed(Path(out) / "sequence.npz", **arrays)
    return profile


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Learn normal behaviour from observe-mode traces.")
    parser.add_argument("traces", nargs="+")
    parser.add_argument("--out", default="profile")
    args = parser.parse_args()
    print(json.dumps(learn(args.traces, args.out).__dict__["trained_on"], indent=2))

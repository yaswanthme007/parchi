"""The decisions. Nothing here knows about HTTP servers, so it is easy to test.

A request passes `before`, goes to the app, then its reply passes `after`.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .config import Settings
from .identity import (
    OWNER,
    STRONG,
    Caller,
    Identities,
    Reading,
    about_the_caller,
    caller_from_token,
    facts_in,
    find_token,
)
from .openapi import SELF_PATHS, ApiMap, Endpoint
from .profile import Profile
from .refs import PERSONAL, Ref, in_request, issued_by
from .sequence import SequenceModel
from .store import Store

READS = {"GET", "HEAD", "OPTIONS"}
FAILURE_WINDOW = 600
CROWD = 3  # an item listed to this many people is a public listing, not a share

# Points added to a session's risk score. The score halves every `risk_half_life` seconds.
RISK = {
    "foreign_read": 45,
    "unproven_write": 45,
    "skipped_step": 30,
    "repeat_use": 15,  # an impatient double click looks the same
    "too_many_failures": 20,
    "probe": 12,
    "kept_going": 10,  # still asking for unproven records after being slowed down
    "unclear_read": 6,
    "odd_sequence": 5,
}


@dataclass
class Event:
    kind: str
    action: str  # blocked | would_block | noted
    reason: str
    endpoint: str
    subject: str
    session: str
    role: str
    object_type: str = ""
    object_id: str = ""
    evidence: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: float = field(default_factory=time.time)


@dataclass
class Call:
    """One request on its way through the guard."""

    caller: Caller
    endpoint: Endpoint
    refs: list[Ref]
    body: dict | None
    claimed: Caller | None = None  # who the token says it is, before the app has vouched for it
    unproven: list[Ref] = field(default_factory=list)
    listed: list[tuple[Ref, str]] = field(default_factory=list)  # slip exists, but for someone else's object
    claims: list[str] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    refused: int | None = None  # HTTP status to answer with instead
    stop: bool = False  # set only in enforce mode
    reading: Reading | None = None
    ended: bool = False
    risk: float = 0.0  # when the request arrived


# Runs a GET against the app with the caller's own credentials: path -> (status, json or None)
Look = Callable[[str], Awaitable[tuple[int, object]]]


class Engine:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        api: ApiMap,
        profile: Profile | None = None,
        sequence: SequenceModel | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.api = api
        self.profile = profile or Profile()
        self.sequence = sequence
        self.identities = Identities(store, settings.hash_key)
        self.mode = settings.mode

    # ---- request ---------------------------------------------------------

    async def who(self, caller: Caller) -> Caller:
        """Trust a token's claims only once the app has vouched for it."""
        return (await self._state(caller))[0]

    async def _state(self, caller: Caller) -> tuple[Caller, bool, float]:
        """Everything known about this session, in one trip: who, ended or not, and risk."""
        name = caller.session
        ok, ended, risk = await self.store.get_many([f"ok:{name}", f"ended:{name}", f"risk:{name}"])
        if caller.signed_in and not ok:
            caller = Caller("session:" + name, name, "user")
        return caller, bool(ended), self._decayed(risk)

    async def vouch(self, caller: Caller) -> None:
        await self.store.put_many({f"ok:{caller.session}": "1"}, self.settings.slip_ttl)

    async def before(self, call: Call, look: Look | None = None) -> Call:
        if self.mode == "observe":
            await self._sort_refs(call)
            return call
        if self._ended(call):
            return call
        await self._sort_refs(call)
        if call.unproven and look and await self._introduce(call, look):
            await self._sort_refs(call)
        if await self._too_risky(call):
            return call
        if call.endpoint.method not in READS:
            await self._check_write(call, look)
            if not call.stop:
                await self._check_steps(call)
            if call.stop:
                await self._release(call)
        return call

    async def _release(self, call: Call) -> None:
        """A one-time value that was not used in the end stays usable."""
        for key in call.claims:
            await self.store.drop(key)
        call.claims.clear()

    async def _introduce(self, call: Call, look: Look) -> bool:
        """Before judging someone new, ask the app who they are. Once per session."""
        claimed, endpoint = call.claimed or call.caller, self.api.who_am_i()
        if not endpoint or not claimed.signed_in:
            return False
        if await self.store.incr(f"met:{claimed.session}", self.settings.slip_ttl) > 1:
            return False
        status, body = await look(endpoint.template)
        if status >= 300 or not isinstance(body, dict):
            return False
        await self.vouch(claimed)
        await self.identities.learn(claimed.subject, facts_in(about_the_caller(claimed, endpoint.template, body)))
        call.caller = claimed
        return True

    def _ended(self, call: Call) -> bool:
        if call.ended:
            call.refused, call.stop = 401, self.mode == "enforce"
            return call.stop
        return False

    async def _too_risky(self, call: Call) -> bool:
        """Slow a suspicious session down. Anything it holds a slip for still opens."""
        if not call.unproven or call.risk < self.settings.throttle_at:
            return False
        call.refused, call.stop = 429, self.mode == "enforce"
        await self._add_risk(call, "kept_going")
        return call.stop

    async def _sort_refs(self, call: Call) -> None:
        """Split references into those with a slip and those without."""
        caller = call.caller
        call.unproven, call.listed, pending = [], [], []
        for ref in call.refs:
            if f"{call.endpoint.name}|{ref.spot}" in self.profile.free_set:
                continue
            kind = "owner" if {ref.field, ref.type, ref.type + "_id"} & OWNER else ref.type
            if (kind == "owner" or kind in STRONG.values()) and await self.identities.owns(caller, kind, ref.value):
                continue
            pending.append(ref)
        if not pending:
            return
        keys = [self._slip(caller.subject, r.type, r.value) for r in pending]
        keys += [self._slip(caller.subject, "*", r.value) for r in pending]
        found = await self.store.get_many(keys)
        for i, ref in enumerate(pending):
            slip = found[i] or found[i + len(pending)]
            if slip is None:
                call.unproven.append(ref)
            elif slip.startswith("listed|"):
                call.listed.append((ref, slip.split("|", 1)[1]))

    async def _check_write(self, call: Call, look: Look | None) -> None:
        """A change cannot be taken back, so an unproven one never reaches the app."""
        if self._custodian(call):
            for ref in call.unproven:
                self._note(call, "staff_lookup", ref, "Staff changed a record that was not in any list given to them.")
            call.unproven.clear()
            return
        if not call.caller.signed_in:
            # Sign-up and guest forms carry IDs too, and a visitor cannot own anything yet.
            call.unproven = [ref for ref in call.unproven if ref.where != "body"]
        for ref in list(call.unproven):
            reader = self.api.reader_of(ref.type)
            if reader and reader.name in self.profile.public_set:
                call.unproven.remove(ref)
                continue
            seen = None
            if reader and look:
                path = "/" + "/".join(ref.value if s.startswith("{") else s for s in reader.segments)
                status, body = await look(path)
                if status < 300:
                    seen = await self.identities.read(call.caller, body)
                    if seen.verdict == "mine":
                        call.unproven.remove(ref)
                        await self._give(call, [(ref.type, ref.value)], "own")
                        continue
            await self._refuse(
                call,
                "unproven_write",
                ref,
                404,
                f"Tried to change {ref.type} {ref.shown}, which this user was never given."
                + (" It belongs to someone else." if seen and seen.verdict == "foreign" else ""),
                {"looked_first": seen is not None, "foreign_fields": seen.fields[:8] if seen else []},
            )
            return
        for ref, via in call.listed:
            await self._refuse(
                call,
                "unproven_write",
                ref,
                404,
                f"Tried to change {ref.type} {ref.shown}. {via} listed it as someone else's.",
                {"listed_by": via},
            )
            return

    async def _check_steps(self, call: Call) -> None:
        name, caller = call.endpoint.name, call.caller
        rule = self.profile.order_by.get(name)
        target = next((r for r in call.refs if r.type == rule["object"]), None) if rule else None
        if target:
            done = await self.store.members(f"did:{self._named(target.type, target.value)}")
            missing = [step for step in rule["needs"] if step not in done]
            if missing:
                await self._refuse(
                    call,
                    "skipped_step",
                    target,
                    409,
                    f"{name} was called before {missing[0]}. In normal use that step always came first.",
                    {"missing": missing, "normal_examples": rule["seen"]},
                )
                return
        for spot in self.profile.once_by.get(name, ()):
            value = _at(call, spot)
            if value is None:
                continue
            key = f"once:{caller.subject}:{name}:{spot}:{self.identities.digest('once', value)}"
            # Claimed before the call, so two copies sent together cannot both pass.
            token = uuid.uuid4().hex
            if await self.store.claim(key, token, self.settings.slip_ttl) != token:
                await self._refuse(
                    call,
                    "repeat_use",
                    target,
                    409,
                    f"The same {spot.split('.')[-1]} was used again on {name}. In normal use each one works once.",
                    {"field": spot},
                )
                return
            call.claims.append(key)
        # Signed-out visitors can share one address, so they are not counted here.
        limit = self.profile.failure_by.get(name) if caller.signed_in else None
        if limit is not None:
            tries = await self.store.incr(f"fails:{caller.subject}:{name}", FAILURE_WINDOW)
            if tries > limit:
                await self._refuse(
                    call,
                    "too_many_failures",
                    None,
                    429,
                    f"{tries} tries in a row on {name}. Normal users stop within {limit}.",
                    {"tries": tries, "limit": limit},
                )

    # ---- reply -----------------------------------------------------------

    async def after(self, call: Call, status: int, body) -> Call:
        ok = 200 <= status < 300
        if not ok:
            await self._after_failure(call, status)
            await self._record_step(call, ok)
            return call
        if call.endpoint.name in self.profile.failure_by:
            await self.store.drop(f"fails:{call.caller.subject}:{call.endpoint.name}")
        if body is not None:
            await self._learn_identity(call, body)
            if call.unproven or call.listed or self.mode == "observe":
                call.reading = await self.identities.read(call.caller, body)
        trusted = True
        if self.mode != "observe" and call.endpoint.method in READS and (call.unproven or call.listed):
            trusted = await self._check_reply(call)
        if trusted and not call.stop:
            await asyncio.gather(self._issue(call, body), self._record_step(call, ok))
        return call

    async def _after_failure(self, call: Call, status: int) -> None:
        await self._release(call)
        if status in (403, 404):
            for ref in call.refs:
                await self.store.drop(self._slip(call.caller.subject, ref.type, ref.value))
        if self.mode != "observe" and status in (403, 404) and call.unproven:
            ref = call.unproven[0]
            self._note(
                call, "probe", ref, f"Asked for {ref.type} {ref.shown}, which it was never given. The app said no."
            )
            await self._add_risk_once(call, "probe", ref)

    async def _check_reply(self, call: Call) -> bool:
        """Second piece of evidence: whose data is in the reply?"""
        reading = call.reading or Reading()
        if call.unproven:
            ref = call.unproven[0]
            if reading.verdict == "mine":
                await self._give(call, [(r.type, r.value) for r in call.unproven], "own")
                return True
            if call.endpoint.name in self.profile.public_set and reading.verdict != "foreign":
                return True
            if reading.verdict == "foreign":
                if self._custodian(call):
                    self._note(
                        call, "staff_lookup", ref, "Staff opened a record that was not in any list given to them."
                    )
                    return True
                await self._refuse(
                    call,
                    "foreign_read",
                    ref,
                    404,
                    f"Asked for {ref.type} {ref.shown}, which this user was never given. "
                    "The reply held another person's data.",
                    {"foreign_fields": reading.fields[:8], "app_sent_it": True},
                )
                return False
            # The reply names nobody. Say so, and let policy decide.
            if self.settings.unclear_reads == "block":
                await self._refuse(
                    call,
                    "unclear_read",
                    ref,
                    404,
                    f"Asked for {ref.type} {ref.shown} without a slip, and the reply does not say whose it is.",
                    {},
                )
            else:
                self._note(
                    call,
                    "unclear_read",
                    ref,
                    f"Opened {ref.type} {ref.shown} without a slip. The reply does not say whose it is.",
                )
                await self._add_risk_once(call, "unclear_read", ref)
            return False
        for ref, via in call.listed:
            if reading.verdict != "foreign" or self._custodian(call):
                continue
            crowd = await self.store.size(f"crowd:{via}:{self._named(ref.type, ref.value)}")
            audience = await self.store.size(f"audience:{via}")
            if crowd >= CROWD and crowd * 2 > audience:
                await self._refuse(
                    call,
                    "foreign_read",
                    ref,
                    404,
                    f"Opened {ref.type} {ref.shown}, which belongs to someone else. "
                    f"{via} shows it to everyone, so being listed there proves nothing.",
                    {"foreign_fields": reading.fields[:8], "app_sent_it": True, "listed_by": via},
                )
                return False
            self._note(call, "shared_read", ref, f"Opened someone else's {ref.type}. {via} had listed it for them.")
        return True

    async def _learn_identity(self, call: Call, body) -> None:
        token = find_token(body)
        if token:  # a login reply: the app itself vouches for this token
            caller = caller_from_token(token)
            await self.vouch(caller)
            await self.identities.learn_claims(caller, token)
            await self._issue(call, body, caller)
            return
        if call.endpoint.method != "GET" or call.refs or not call.caller.signed_in:
            return
        claimed = call.claimed or call.caller
        mine = about_the_caller(claimed, call.endpoint.template, body)
        if mine is not None and SELF_PATHS & set(call.endpoint.template.lower().split("/")):
            await self.vouch(claimed)
            await self.identities.learn(claimed.subject, facts_in(mine))

    async def _issue(self, call: Call, body, caller: Caller | None = None) -> None:
        """Write a slip for every ID in a reply this user was entitled to see."""
        caller = caller or call.caller
        items = issued_by(self.api, call.endpoint, body)
        if not items:
            return
        readings = await self.identities.read_many(caller, [item for item, _ in items])
        own, listed, named = [], [], []
        for (_, ids), reading in zip(items, readings):
            (listed if reading.verdict == "foreign" else own).extend(ids)
            if reading.verdict != "none":
                named.extend(ids)
        # How many different people this endpoint shows an owned item to, its owner included.
        endpoint, ttl = call.endpoint.name, self.settings.slip_ttl
        crowd = [f"crowd:{endpoint}:{self._named(t, v)}" for t, v in dict.fromkeys(named)]
        # A reply to a proven request may mention other people's objects; those are second-hand.
        fresh = [pair for pair in listed if pair not in set(own)]
        await asyncio.gather(
            self._give(call, own, "own", caller),
            self._give(call, fresh, "listed", caller),
            self.store.add_many([*crowd, f"audience:{endpoint}"], caller.subject, ttl),
        )

    async def _give(self, call: Call, ids: list[tuple[str, str]], strength: str, caller: Caller | None = None) -> None:
        subject = (caller or call.caller).subject
        keys = [self._slip(subject, t, v) for t, v in dict.fromkeys(ids)]
        if strength == "listed" and keys:  # never downgrade a real slip
            have = await self.store.get_many(keys)
            keys = [k for k, slip in zip(keys, have) if not (slip and slip.startswith("own|"))]
        await self.store.put_many({k: f"{strength}|{call.endpoint.name}" for k in keys}, self.settings.slip_ttl)

    async def _record_step(self, call: Call, ok: bool) -> None:
        name = call.endpoint.name
        if ok and call.endpoint.method not in READS:
            for ref in call.refs:
                await self.store.add(f"did:{self._named(ref.type, ref.value)}", name, self.settings.slip_ttl)
        if self.sequence is None or self.mode == "observe":
            return
        step = f"{name} {'ok' if ok else 'fail'}"
        session = call.caller.session
        position, history = await self.store.remember(f"steps:{session}", step, 24, 3600)
        score = self.sequence.surprise(session, call.caller.role, position, history, step)
        odd = score > self.sequence.threshold and self.sequence.token(step)
        if odd and await self.store.incr(f"odd:{session}:{step}", 3600) == 1:
            self._note(
                call,
                "odd_sequence",
                None,
                f"{name} is an unusual next step for this kind of user.",
                {"surprise": round(score, 2), "usual_limit": round(self.sequence.threshold, 2)},
            )
            # The model only backs up other evidence. On its own it never slows anyone down.
            if await self.risk(session) >= RISK["probe"]:
                await self._add_risk(call, "odd_sequence")

    # ---- shared ----------------------------------------------------------

    def _named(self, kind: str, value: str) -> str:
        """An object's name in the store. Personal ID numbers are hashed; the wildcard may hold one too."""
        if kind in PERSONAL or kind == "*":
            value = self.identities.digest(kind, value)
        return f"{kind}:{value}"

    def _slip(self, subject: str, kind: str, value: str) -> str:
        return f"slip:{subject}:{self._named(kind, value)}"

    def _custodian(self, call: Call) -> bool:
        return f"{call.caller.role}|{call.endpoint.name}" in self.profile.custodian_set

    async def _refuse(self, call: Call, kind: str, ref: Ref | None, status: int, reason: str, evidence: dict) -> None:
        enforce = self.mode == "enforce"
        self._event(call, kind, "blocked" if enforce else "would_block", ref, reason, evidence)
        call.refused, call.stop = status, enforce
        await self._add_risk(call, kind)

    def _note(self, call: Call, kind: str, ref: Ref | None, reason: str, evidence: dict | None = None) -> None:
        self._event(call, kind, "noted", ref, reason, evidence or {})

    @staticmethod
    def _event(call: Call, kind: str, action: str, ref: Ref | None, reason: str, evidence: dict) -> None:
        call.events.append(
            Event(
                kind,
                action,
                reason,
                call.endpoint.name,
                call.caller.subject,
                call.caller.session,
                call.caller.role,
                ref.type if ref else "",
                ref.shown if ref else "",
                evidence,
            )
        )

    async def risk(self, session: str) -> float:
        return self._decayed((await self.store.get_many([f"risk:{session}"]))[0])

    def _decayed(self, raw: str | None) -> float:
        if not raw:
            return 0.0
        score, at = raw.split("|")
        return float(score) * 0.5 ** ((time.time() - float(at)) / self.settings.risk_half_life)

    async def _add_risk_once(self, call: Call, kind: str, ref: Ref) -> None:
        """Refreshing one page is not enumeration, so each object counts once per session."""
        if await self.store.incr(f"counted:{call.caller.session}:{self._named(ref.type, ref.value)}", 24 * 3600) == 1:
            await self._add_risk(call, kind)

    async def _add_risk(self, call: Call, kind: str) -> None:
        session = call.caller.session
        score = await self.risk(session) + RISK[kind]
        await self.store.put_many({f"risk:{session}": f"{score:.3f}|{time.time():.3f}"}, 24 * 3600)
        if score >= self.settings.revoke_at and self.mode == "enforce" and call.caller.signed_in:
            await self.store.put_many({f"ended:{session}": "1"}, self.settings.revoke_seconds)
            self._event(
                call,
                "session_ended",
                "blocked",
                None,
                "Too many warnings in one session, so it was ended.",
                {"risk": round(score)},
            )

    async def open_call(self, claimed: Caller, method: str, path: str, query, body) -> Call:
        endpoint, params = self.api.match(method, path)
        refs = in_request(self.api, endpoint, params, query, body)
        body = body if isinstance(body, dict) else None
        caller, ended, risk = await self._state(claimed)
        return Call(caller, endpoint, refs, body, claimed, ended=ended, risk=risk)


def _at(call: Call, spot: str) -> str | None:
    where, _, name = spot.partition(".")
    if where == "body":
        value = (call.body or {}).get(name)
        return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else None
    return next((r.value for r in call.refs if r.spot == spot), None)

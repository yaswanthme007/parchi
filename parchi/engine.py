"""The decisions. Nothing here knows about HTTP servers, so it is easy to test.

A request passes `before`, goes to the app, then its reply passes `after`.

A slip records how a person came by an ID, and not every way is worth the same:

    own     the app showed that it is theirs, or they created it
    listed  the app listed it for them and named someone else as the owner
    seen    the app mentioned the ID and did not say whose it is

Only `own` lets a change through. The other two are leads, and are checked again
when they are used.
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
from .refs import MAX_ISSUED, PERSONAL, Ref, in_request, issued_by
from .sequence import SequenceModel, step_name
from .store import Store

READS = {"GET", "HEAD", "OPTIONS"}
FAILURE_WINDOW = 600
CROWD = 3  # an item listed to this many people is a public listing, not a share

# Points added to a session's risk score. The score halves every `risk_half_life` seconds.
RISK = {
    "foreign_read": 45,
    "unproven_write": 45,
    "skipped_step": 30,
    "wrong_role": 30,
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


@dataclass(frozen=True)
class Slip:
    """How someone came by an ID. Stored as `strength|endpoint`, plus `|q` for a filtered list."""

    strength: str
    via: str
    filtered: bool = False

    @classmethod
    def read(cls, text: str) -> Slip:
        strength, via, *rest = text.split("|")
        return cls(strength, via, bool(rest))

    @property
    def personal(self) -> bool:
        """Came from a page about the person themselves, such as /me/shared."""
        return bool(SELF_PATHS & set(self.via.lower().split("/")))

    @property
    def rank(self) -> int:
        return {"own": 3, "listed": 2}.get(self.strength, int(self.personal))

    def beats(self, old: Slip) -> bool:
        """Between equals the first list stays on record, so it can be asked again later."""
        return self.rank > old.rank or self.via == old.via


@dataclass
class Call:
    """One request on its way through the guard."""

    caller: Caller
    endpoint: Endpoint
    refs: list[Ref]
    body: dict | None
    claimed: Caller | None = None  # who the token says it is, before the app has vouched for it
    unproven: list[Ref] = field(default_factory=list)
    listed: list[tuple[Ref, Slip]] = field(default_factory=list)  # slip exists, but for someone else's object
    seen: list[tuple[Ref, Slip]] = field(default_factory=list)  # slip exists, but the app never said whose it is
    held: list[Ref] = field(default_factory=list)  # slip says it is theirs
    slips: list[str] = field(default_factory=list)  # how each reference was held when the request arrived
    filtered: bool = False  # the query string chose what to show, so a missing item means little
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
        await self._check_role(call, look)
        if call.stop:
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

    async def _check_role(self, call: Call, look: Look | None) -> None:
        """Some actions were only ever used by one kind of account."""
        rule = self.profile.role_by.get(call.endpoint.name)
        if not rule or call.caller.role in rule["roles"]:
            return
        if look and await self._introduce(call, look) and call.caller.role in rule["roles"]:
            return
        allowed = " and ".join(rule["roles"])
        await self._refuse(
            call,
            "wrong_role",
            None,
            # Someone the app has not vouched for may only need to sign in again.
            403 if call.caller.signed_in and call.caller == call.claimed else 401,
            f"A {call.caller.role} account used {call.endpoint.name}. In normal use only {allowed} accounts do.",
            {"usual_roles": rule["roles"], "normal_examples": rule["seen"]},
        )

    async def _too_risky(self, call: Call) -> bool:
        """Slow a suspicious session down. Anything it holds a slip for still opens."""
        if not call.unproven or call.risk < self.settings.throttle_at:
            return False
        call.refused, call.stop = 429, self.mode == "enforce"
        await self._add_risk(call, "kept_going")
        return call.stop

    async def _sort_refs(self, call: Call) -> None:
        """Sort references by what their slip is worth."""
        caller = call.caller
        call.unproven, call.listed, call.seen, call.held, pending = [], [], [], [], []
        call.slips = []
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
            text = found[i] or found[i + len(pending)]
            slip = Slip.read(text) if text else None
            call.slips.append(slip.strength if slip else "none")
            if slip is None:
                call.unproven.append(ref)
            elif slip.strength == "own":
                call.held.append(ref)
            else:
                (call.listed if slip.strength == "listed" else call.seen).append((ref, slip))

    async def _check_write(self, call: Call, look: Look | None) -> None:
        """A change cannot be taken back, so an unproven one never reaches the app."""
        if self._custodian(call):
            for ref in call.unproven:
                self._note(call, "staff_lookup", ref, "Staff changed a record that was not in any list given to them.")
            call.unproven.clear()
            return
        # A mention is not permission, so an ID that was only seen is checked like a new one.
        leads = {ref: slip for ref, slip in call.seen}
        if not call.caller.signed_in:
            # Sign-up and guest forms carry IDs too, and a visitor cannot own anything yet.
            call.unproven = [ref for ref in call.unproven if ref.where != "body"]
        for ref in [*call.unproven, *leads]:
            reader = self.api.reader_of(ref.type)
            if reader and reader.name in self.profile.public_set:
                if ref not in leads:
                    call.unproven.remove(ref)
                continue
            seen = None
            if reader and look:
                path = "/" + "/".join(ref.value if s.startswith("{") else s for s in reader.segments)
                status, body = await look(path)
                if status < 300:
                    seen = await self.identities.read(call.caller, body)
                    if seen.verdict == "mine" or (ref in leads and seen.verdict != "foreign"):
                        if ref not in leads:
                            call.unproven.remove(ref)
                        await self._give(call, [(ref.type, ref.value)], "own")
                        continue
                    if seen.verdict == "none" and ref.where == "body":
                        # Such as a product put in a basket: the app describes it, and it is nobody's.
                        call.unproven.remove(ref)
                        await self._give(call, [(ref.type, ref.value)], "own")
                        continue
            elif ref in leads:
                continue  # nothing to compare with, and the app did mention it
            await self._refuse(
                call,
                "unproven_write",
                ref,
                404,
                (
                    f"Tried to change {ref.type} {ref.shown}. {leads[ref].via} mentioned it, "
                    "but that is not permission."
                    if ref in leads
                    else f"Tried to change {ref.type} {ref.shown}, which this user was never given."
                )
                + (" It belongs to someone else." if seen and seen.verdict == "foreign" else ""),
                {"looked_first": seen is not None, "foreign_fields": seen.fields[:8] if seen else []},
            )
            return
        for ref, slip in call.listed:
            await self._refuse(
                call,
                "unproven_write",
                ref,
                404,
                f"Tried to change {ref.type} {ref.shown}. {slip.via} listed it as someone else's, "
                "which lets this user look but not change.",
                {"listed_by": slip.via},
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

    async def after(self, call: Call, status: int, body, look: Look | None = None) -> Call:
        ok = 200 <= status < 300
        if not ok:
            await self._after_failure(call, status)
            await self._record_step(call, ok)
            return call
        if call.endpoint.name in self.profile.failure_by:
            await self.store.drop(f"fails:{call.caller.subject}:{call.endpoint.name}")
        if body is not None:
            await self._learn_identity(call, body)
            recheck = call.held and call.endpoint.method in READS and self.api.shows(call.endpoint, call.held[-1].type)
            if call.unproven or call.listed or call.seen or recheck or self.mode == "observe":
                call.reading = await self.identities.read(call.caller, body)
        trusted = True
        if self.mode != "observe" and call.endpoint.method in READS and call.reading:
            trusted = await self._check_reply(call, body, look)
        if trusted and not call.stop:
            await asyncio.gather(self._issue(call, body), self._record_step(call, ok))
        else:
            await self._record_step(call, ok, done=False)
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

    async def _check_reply(self, call: Call, body, look: Look | None) -> bool:
        """Second piece of evidence: whose data is in the reply?"""
        reading = call.reading or Reading()
        foreign = {"foreign_fields": reading.fields[:8], "app_sent_it": True}
        if call.unproven:
            ref = call.unproven[0]
            if reading.verdict == "mine":
                await self._give(call, self._shown_as_mine(call, body), "own")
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
                    foreign,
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
        if reading.verdict == "mine" and call.seen:
            await self._give(call, self._shown_as_mine(call, body), "own")
        if reading.verdict != "foreign" or self._custodian(call):
            return True
        for ref, slip in [*call.listed, *call.seen]:
            why = await self._why_not_shared(call, ref, slip, look)
            if why:
                await self.store.drop(self._slip(call.caller.subject, ref.type, ref.value))
                await self._refuse(
                    call,
                    "foreign_read",
                    ref,
                    404,
                    f"Opened {ref.type} {ref.shown}, which belongs to someone else. {why}",
                    {**foreign, "listed_by": slip.via},
                )
                return False
            self._note(
                call, "shared_read", ref, f"Opened someone else's {ref.type}. {slip.via} had listed it for them."
            )
        if call.held and not (call.listed or call.seen) and not reading.mine and _names_other_owner(call, body):
            ref = call.held[-1]
            await self.store.drop(self._slip(call.caller.subject, ref.type, ref.value))
            await self._refuse(
                call,
                "foreign_read",
                ref,
                404,
                f"Opened {ref.type} {ref.shown}, which used to be theirs. The app now names another owner.",
                foreign,
            )
            return False
        return True

    async def _why_not_shared(self, call: Call, ref: Ref, slip: Slip, look: Look | None) -> str:
        """Someone else's object was opened through a list. Empty when that list still explains it."""
        if slip.strength == "seen" and not slip.personal:
            return f"{slip.via} mentions its ID without saying whose it is, and a mention is not permission."
        crowd = await self.store.size(f"crowd:{slip.via}:{self._named(ref.type, ref.value)}")
        audience = await self.store.size(f"audience:{slip.via}")
        if crowd >= CROWD and crowd * 2 > audience:
            return f"{slip.via} shows it to everyone, so being listed there proves nothing."
        # Sharing can be withdrawn, so ask the list again instead of trusting an old slip.
        if look and not slip.filtered and slip.via.startswith("GET ") and "{" not in slip.via:
            endpoint, _ = self.api.match("GET", slip.via[4:])
            status, body = await look(endpoint.template)
            if status in (403, 404):
                return f"{slip.via} is no longer open to them."
            if status < 300:
                now = [pair for _, ids in issued_by(self.api, endpoint, body) for pair in ids]
                if len(now) < MAX_ISSUED and not {(ref.type, ref.value), ("*", ref.value)} & set(now):
                    return f"{slip.via} listed it earlier but no longer does, so access was withdrawn."
        return ""

    def _shown_as_mine(self, call: Call, body) -> list[tuple[str, str]]:
        """References this reply really is about. Any others in the request prove nothing."""
        refs = [*call.unproven, *(ref for ref, _ in call.seen)]
        if len(call.refs) == 1:
            return [(ref.type, ref.value) for ref in refs]
        shown = {pair for _, ids in issued_by(self.api, call.endpoint, body) for pair in ids}
        shown |= {("*", value) for _, value in shown} if any(kind == "*" for kind, _ in shown) else set()
        return [(ref.type, ref.value) for ref in refs if (ref.type, ref.value) in shown]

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
        proven = bool(call.refs) and not (call.unproven or call.listed or call.seen)
        proven = proven or bool(call.reading and call.reading.verdict == "mine")
        made = () if call.endpoint.method in READS or not isinstance(body, dict) else (body, *body.values())
        own, listed, seen, named = [], [], [], []
        for (item, ids), reading in zip(items, readings):
            if reading.verdict == "foreign":
                listed.extend(ids)
            elif reading.verdict == "mine" or proven or any(item is part for part in made):
                own.extend(ids)
            else:
                seen.extend(ids)
            if reading.verdict != "none":
                named.extend(ids)
        # How many different people this endpoint shows an owned item to, its owner included.
        endpoint, ttl = call.endpoint.name, self.settings.slip_ttl
        crowd = [f"crowd:{endpoint}:{self._named(t, v)}" for t, v in dict.fromkeys(named)]
        # A reply to a proven request may mention other people's objects; those are second-hand.
        mine = set(own)
        fresh = [pair for pair in listed if pair not in mine]
        rest = [pair for pair in seen if pair not in mine and pair not in set(fresh)]
        await asyncio.gather(
            self._give(call, own, "own", caller),
            self._give(call, fresh, "listed", caller),
            self._give(call, rest, "seen", caller),
            self.store.add_many([*crowd, f"audience:{endpoint}"], caller.subject, ttl),
        )

    async def _give(self, call: Call, ids: list[tuple[str, str]], strength: str, caller: Caller | None = None) -> None:
        subject = (caller or call.caller).subject
        keys = [self._slip(subject, t, v) for t, v in dict.fromkeys(ids)]
        slip = Slip(strength, call.endpoint.name, call.filtered)
        if strength != "own" and keys:  # never replace a slip with a weaker one
            have = await self.store.get_many(keys)
            keys = [k for k, old in zip(keys, have) if not old or slip.beats(Slip.read(old))]
        text = f"{strength}|{slip.via}" + ("|q" if slip.filtered else "")
        await self.store.put_many(dict.fromkeys(keys, text), self.settings.slip_ttl)

    async def _record_step(self, call: Call, ok: bool, done: bool = True) -> None:
        name, write = call.endpoint.name, call.endpoint.method not in READS
        if ok and done and write:
            for ref in call.refs:
                await self.store.add(f"did:{self._named(ref.type, ref.value)}", name, self.settings.slip_ttl)
        if self.sequence is None or self.mode == "observe":
            return
        verdict = call.reading.verdict if call.reading else None
        step = step_name(name, ok, write, call.slips, verdict, self.sequence.evidence)
        session = call.caller.session
        position, history = await self.store.remember(f"steps:{session}", step, 24, 3600)
        score = self.sequence.surprise(session, call.caller.role, position, history, step)
        odd = score > self.sequence.threshold and self.sequence.knows(step)
        model = {"surprise": round(score, 2), "usual_limit": round(self.sequence.threshold, 2)}
        refused = next((e for e in call.events if e.action != "noted"), None)
        if refused:  # one line in the console, with the model's opinion next to the hard evidence
            refused.evidence = {**refused.evidence, "model": {**model, "agrees": bool(odd)}}
        elif odd and await self.store.incr(f"odd:{session}:{step}", 3600) == 1:
            self._note(
                call,
                "odd_sequence",
                None,
                f"{name} is an unusual next step for this kind of user.",
                model,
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
        return Call(caller, endpoint, refs, body, claimed, ended=ended, risk=risk, filtered=bool(query))


def _names_other_owner(call: Call, body) -> bool:
    """The object itself carries an owner field, and it is not this person."""
    facts = (
        facts_in({k: v for k, v in body.items() if not isinstance(v, (dict, list))}) if isinstance(body, dict) else []
    )
    return any(f.kind == "owner" and f.value != call.caller.subject.lower() for f in facts)


def _at(call: Call, spot: str) -> str | None:
    where, _, name = spot.partition(".")
    if where == "body":
        value = (call.body or {}).get(name)
        return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else None
    return next((r.value for r in call.refs if r.spot == spot), None)

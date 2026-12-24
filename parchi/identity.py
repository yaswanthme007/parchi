"""Who is asking, and whose data is in a reply.

Values are compared as keyed hashes. Raw names, emails or ID numbers never reach
the store or the database.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass, field

from .names import snake
from .store import Store

OWNER = {
    "owner",
    "owner_id",
    "user",
    "user_id",
    "username",
    "customer_id",
    "citizen_id",
    "account_holder_id",
    "holder_id",
    "patient_id",
    "student_id",
    "member_id",
    "created_by",
    "uid",
    "sub",
}
STRONG = {
    "pan": "pan",
    "pan_number": "pan",
    "aadhaar": "aadhaar",
    "aadhaar_number": "aadhaar",
    "email": "email",
    "umail": "email",
    "phone": "phone",
    "mobile": "phone",
    "phone_number": "phone",
    "mobile_number": "phone",
    "account_number": "account",
    "bank_account": "account",
    "passport": "passport",
    "ssn": "ssn",
}
WEAK = {"name": "name", "full_name": "name", "holder_name": "name", "customer_name": "name"}
WEIGHT = {"owner": 3, "name": 1}
MAX_FINDINGS = 200
IDENTITY_TTL = 30 * 24 * 3600


@dataclass(frozen=True)
class Caller:
    subject: str  # stable per person
    session: str  # one login; what gets throttled or ended
    role: str = "user"
    signed_in: bool = True


@dataclass(frozen=True)
class Fact:
    kind: str
    value: str
    path: str = ""

    @property
    def weight(self) -> int:
        return WEIGHT.get(self.kind, 2)


@dataclass
class Reading:
    """What a reply says about ownership."""

    verdict: str = "none"  # mine | foreign | unclear | none
    mine: int = 0
    foreign: int = 0
    fields: list[str] = field(default_factory=list)  # personal fields in the reply, by name only


def kind_of(key: str) -> str | None:
    key = snake(key)
    if key in OWNER:
        return "owner"
    return STRONG.get(key) or WEAK.get(key)


def clean(kind: str, value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip().lower()
    if not text or "*" in text or "xxx" in text:  # masked values identify nobody
        return None
    if kind == "phone":
        digits = re.sub(r"\D", "", text)
        return digits[-10:] if len(digits) >= 8 else None
    return re.sub(r"\s+", " ", text)


def facts_in(node, path: str = "", out: list[Fact] | None = None) -> list[Fact]:
    out = [] if out is None else out
    if len(out) >= MAX_FINDINGS:
        return out
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{path}.{key}" if path else str(key)
            if isinstance(value, (dict, list)):
                facts_in(value, here, out)
                continue
            kind = kind_of(str(key))
            text = clean(kind, value) if kind else None
            if text:
                out.append(Fact(kind, text, here))
    elif isinstance(node, list):
        for item in node:
            facts_in(item, path + "[]", out)
    return out


def decode_claims(token: str) -> dict:
    """Read a JWT without trusting it.

    The upstream app checks the signature. Nothing is learned from a request the
    upstream refuses, and risk is counted per token, so a forged token can only
    hurt itself.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return {}
    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return claims if isinstance(claims, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def flatten(claims: dict) -> dict[str, object]:
    flat = {}
    for key, value in claims.items():
        if isinstance(value, dict):
            for inner, v in value.items():
                flat.setdefault("user_id" if snake(inner) == "id" else inner, v)
        else:
            flat[key] = value
    return flat


def caller_from_token(token: str) -> Caller:
    session = hashlib.sha256(token.encode()).hexdigest()[:20]
    claims = flatten(decode_claims(token))
    for key in ("sub", "user_id", "userId", "uid", "id", "username", "email"):
        if claims.get(key) not in (None, ""):
            return Caller(str(claims[key]), session, str(claims.get("role") or "user"))
    return Caller("session:" + session, session)


def find_token(node, depth: int = 0) -> str | None:
    """A JWT handed out in a login reply."""
    if depth > 3:
        return None
    if isinstance(node, dict):
        for value in node.values():
            if isinstance(value, str) and value.startswith("ey") and value.count(".") == 2:
                return value
            found = find_token(value, depth + 1) if isinstance(value, dict) else None
            if found:
                return found
    return None


class Identities:
    def __init__(self, store: Store, key: str) -> None:
        self._store = store
        self._key = key.encode()
        self._recent: dict[tuple, float] = {}  # facts stored in the last hour, to skip repeat writes

    def digest(self, kind: str, value: str) -> str:
        return hmac.new(self._key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()[:24]

    async def learn(self, subject: str, facts: list[Fact]) -> None:
        """Remember facts about a person, first come first served.

        A value already claimed by someone else is not accepted, so putting a
        victim's phone number in your own profile does not make it yours.
        """
        now = time.time()
        todo = [f for f in dict.fromkeys(facts) if self._recent.get((subject, f.kind, f.value), 0) < now]
        if len(self._recent) > 50_000:
            self._recent.clear()

        async def one(fact: Fact) -> None:
            digest = self.digest(fact.kind, fact.value)
            if fact.kind != "name":  # names collide, so nobody can claim one
                if await self._store.claim(f"of:{digest}", subject, IDENTITY_TTL) != subject:
                    return
                await self._store.add(f"kinds:{subject}", fact.kind, IDENTITY_TTL)
            await self._store.add(f"id:{subject}", digest, IDENTITY_TTL)
            self._recent[(subject, fact.kind, fact.value)] = now + 3600

        await asyncio.gather(*(one(fact) for fact in todo))

    async def learn_claims(self, caller: Caller, token: str) -> None:
        facts = facts_in({**flatten(decode_claims(token)), "sub": caller.subject})
        await self.learn(caller.subject, facts)

    async def owns(self, caller: Caller, kind: str, value: str) -> bool:
        text = clean(kind, value)
        if text is None:
            return False
        if kind == "owner" and text == caller.subject.lower():
            return True
        return self.digest(kind, text) in await self._store.members(f"id:{caller.subject}")

    async def read_many(self, caller: Caller, nodes: list) -> list[Reading]:
        """Judge several objects with one round trip to the store."""
        groups = [facts_in(node) for node in nodes]
        if not any(groups):
            return [Reading() for _ in nodes]
        digests = {f: self.digest(f.kind, f.value) for group in groups for f in group}
        order = list(dict.fromkeys(digests.values()))
        own, kinds, found = await asyncio.gather(
            self._store.members(f"id:{caller.subject}"),
            self._store.members(f"kinds:{caller.subject}"),
            self._store.get_many([f"of:{d}" for d in order]),
        )
        owners = dict(zip(order, found))
        return [self._judge(caller, group, digests, own, kinds, owners) for group in groups]

    async def read(self, caller: Caller, node) -> Reading:
        return (await self.read_many(caller, [node]))[0]

    def _judge(self, caller, facts, digests, own, kinds, owners) -> Reading:
        if not facts:
            return Reading()
        reading, seen = Reading(fields=list(dict.fromkeys(f.path for f in facts))), set()
        for fact in facts:
            digest = digests[fact]
            if digest in seen:
                continue
            seen.add(digest)
            owner = owners.get(digest)
            is_me = digest in own or (fact.kind == "owner" and fact.value == caller.subject.lower())
            if is_me:
                reading.mine += fact.weight
            elif (owner and owner != caller.subject) or self._comparable(caller, fact, kinds, own):
                reading.foreign += fact.weight
        if reading.mine and reading.mine >= reading.foreign:
            reading.verdict = "mine"
        elif reading.foreign >= 2:
            reading.verdict = "foreign"
        else:
            reading.verdict = "unclear"
        return reading

    @staticmethod
    def _comparable(caller: Caller, fact: Fact, kinds: set[str], own: set[str]) -> bool:
        """A mismatch counts only if we know what this person's value should be."""
        if not caller.signed_in:
            return fact.kind != "name"
        if fact.kind == "owner":
            return not caller.subject.startswith("session:")
        if fact.kind == "name":
            return bool(own)
        return fact.kind in kinds


SELF_WORDS = {"me", "self", "whoami", "profile", "account", "session"}


def about_the_caller(caller: Caller, template: str, node) -> dict | None:
    """The part of a reply that describes the caller, or None if that is not certain."""
    if not isinstance(node, dict):
        return None
    inner = [v for k, v in node.items() if isinstance(v, dict) and snake(k) in {"data", "user", "profile"}]
    body = {k: v for k, v in (inner[0] if len(inner) == 1 else node).items() if not isinstance(v, list)}
    names_me = any(f.kind == "owner" and f.value == caller.subject.lower() for f in facts_in(body))
    if names_me or SELF_WORDS & set(template.lower().split("/")):
        return body
    return None

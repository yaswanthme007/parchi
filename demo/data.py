"""Tables and made-up people for the demo portal. Nobody here is real."""

from __future__ import annotations

import hashlib
import random
from functools import lru_cache

from sqlalchemy import Column, ForeignKey, Index, Integer, MetaData, String, Table, UniqueConstraint, create_engine
from sqlalchemy.pool import StaticPool

meta = MetaData()
people = Table(
    "people",
    meta,
    Column("citizen_id", Integer, primary_key=True),
    Column("username", String(40), unique=True, nullable=False),
    Column("password", String(128), nullable=False),
    Column("role", String(20), nullable=False),
    Column("name", String(80), nullable=False),
    Column("email", String(120), nullable=False),
    Column("phone", String(20), nullable=False),
    Column("pan", String(10), unique=True, nullable=False),
    Column("bank_account", String(20), nullable=False),
    Column("income", Integer, nullable=False),
)
records = Table(
    "records",
    meta,
    Column("record_id", Integer, primary_key=True),
    Column("citizen_id", ForeignKey("people.citizen_id"), nullable=False, index=True),
    Column("kind", String(60), nullable=False),
    Column("address", String(160), nullable=False),
    Column("status", String(20), nullable=False),
)
shares = Table(
    "shares",
    meta,
    Column("record_id", ForeignKey("records.record_id"), primary_key=True),
    Column("with_citizen_id", ForeignKey("people.citizen_id"), primary_key=True),
)
services = Table(
    "services",
    meta,
    Column("service_id", Integer, primary_key=True),
    Column("title", String(80), nullable=False),
    Column("fee", Integer, nullable=False),
)
applications = Table(
    "applications",
    meta,
    Column("application_id", Integer, primary_key=True),
    Column("citizen_id", ForeignKey("people.citizen_id"), nullable=False, index=True),
    Column("service_id", ForeignKey("services.service_id"), nullable=False),
    Column("fee_due", Integer, nullable=False),
    Column("documents", Integer, nullable=False),
    Column("status", String(20), nullable=False),
)
waivers = Table(
    "waivers",
    meta,
    Column("waiver_id", Integer, primary_key=True),
    Column("code", String(20), nullable=False),
    Column("citizen_id", ForeignKey("people.citizen_id"), nullable=False),
    UniqueConstraint("code", "citizen_id"),
    Index("waivers_citizen", "citizen_id"),
)

FIRST = ["Ravi", "Priya", "Arjun", "Meena", "Kiran", "Sana", "Vikram", "Lakshmi", "Farhan", "Divya", "Suresh", "Anita"]
LAST = ["Kumar", "Reddy", "Sharma", "Iyer", "Khan", "Das", "Patil", "Nair", "Gupta", "Bose"]
KINDS = ["Residence certificate", "Income certificate", "Property tax record", "Birth certificate", "Water connection"]
STREETS = ["Lake Road", "Temple Street", "Station Road", "Market Lane", "Hill View", "Canal Road"]
SERVICES = [
    ("Residence certificate", 120),
    ("Income certificate", 80),
    ("Trade licence", 500),
    ("Water connection", 300),
    ("Building permit", 900),
    ("Event permission", 250),
]
PASSWORD = "demo-pass"
CITIZENS, CLERKS = 60, 6


def hash_password(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=salt.encode(), n=1024, r=8, p=1).hex()


@lru_cache(maxsize=256)
def person(n: int) -> dict:
    first, last = FIRST[n % len(FIRST)], LAST[(n * 7 + n // len(FIRST)) % len(LAST)]
    username = f"{first}{n + 1}".lower()
    clerk = n >= CITIZENS
    return {
        "citizen_id": 5001 + n,
        "username": f"clerk{n - CITIZENS + 1}" if clerk else username,
        "password": hash_password(PASSWORD, username),
        "role": "clerk" if clerk else "citizen",
        "name": f"{first} {last}",
        "email": f"{username}@example.com",
        "phone": f"90000{n + 10001:05d}",
        "pan": f"ZZZP{chr(65 + n % 26)}{1001 + n}{chr(65 + n // 26)}",
        "bank_account": f"0000{77001000 + n * 37}",
        "income": 180_000 + (n * 7919) % 900_000,
    }


def connect(url: str = "sqlite://"):
    options: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        options["connect_args"] = {"check_same_thread": False}
        if url == "sqlite://":
            options["poolclass"] = StaticPool
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://"), **options)


def create(url: str = "sqlite://"):
    db = connect(url)
    reset(db)
    return db


def reset(db) -> None:
    rng = random.Random(11)
    meta.drop_all(db)
    meta.create_all(db)
    everyone = [person(n) for n in range(CITIZENS + CLERKS)]
    paper, shared, codes = [], [], []
    record_id = 101
    for n in range(CITIZENS):
        for kind in rng.sample(KINDS, rng.choice([2, 3, 3])):
            paper.append(
                {
                    "record_id": record_id,
                    "citizen_id": 5001 + n,
                    "kind": kind,
                    "address": f"{rng.randint(1, 220)} {rng.choice(STREETS)}, Nilgaon",
                    "status": rng.choice(["Approved", "Approved", "In review"]),
                }
            )
            record_id += 1
        for c in range(3):
            codes.append({"code": f"RELIEF{n + 1:02d}{'ABC'[c]}", "citizen_id": 5001 + n})
    # Some families share a record, which is a legitimate reason to open someone else's.
    for n in range(0, CITIZENS, 4):
        mine = next(r for r in paper if r["citizen_id"] == 5001 + n)
        shared.append({"record_id": mine["record_id"], "with_citizen_id": 5001 + n + 1})
    with db.begin() as tx:
        tx.execute(people.insert(), everyone)
        tx.execute(records.insert(), paper)
        tx.execute(shares.insert(), shared)
        tx.execute(
            services.insert(), [{"service_id": i + 1, "title": t, "fee": f} for i, (t, f) in enumerate(SERVICES)]
        )
        tx.execute(waivers.insert(), codes)

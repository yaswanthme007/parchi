"""Event log and traffic counts, in PostgreSQL or SQLite. Written in the background."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import Counter, deque
from dataclasses import asdict

from sqlalchemy import Column, Float, Index, Integer, MetaData, String, Table, Text, create_engine, func, select
from sqlalchemy.pool import StaticPool

from .engine import Event

meta = MetaData()
events = Table(
    "events",
    meta,
    Column("id", String(12), primary_key=True),
    Column("ts", Float, nullable=False),
    Column("kind", String(32), nullable=False),
    Column("action", String(16), nullable=False),
    Column("reason", Text, nullable=False),
    Column("endpoint", String(300), nullable=False),
    Column("subject", String(200), nullable=False),
    Column("session", String(40), nullable=False),
    Column("role", String(60), nullable=False),
    Column("object_type", String(80), nullable=False),
    Column("object_id", String(200), nullable=False),
    Column("evidence", Text, nullable=False),
    Index("events_ts", "ts"),
    Index("events_endpoint", "endpoint", "kind"),
    Index("events_session", "session", "ts"),
)
traffic = Table(
    "traffic",
    meta,
    Column("minute", Integer, primary_key=True),
    Column("outcome", String(12), primary_key=True),  # passed | stopped
    Column("count", Integer, nullable=False),
)


class EventLog:
    def __init__(self, url: str) -> None:
        options: dict = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            options["connect_args"] = {"check_same_thread": False}
            if url in ("sqlite://", "sqlite:///:memory:"):
                options["poolclass"] = StaticPool
        self.db = create_engine(url.replace("postgresql://", "postgresql+psycopg://"), **options)
        meta.create_all(self.db)
        self._queue: deque[Event] = deque(maxlen=50_000)
        self._counts: Counter[tuple[int, str]] = Counter()
        self._listeners: set[asyncio.Queue] = set()
        self._task: asyncio.Task | None = None
        self._writing = asyncio.Lock()

    # ---- writing ---------------------------------------------------------

    def count(self, outcome: str) -> None:
        self._counts[(int(time.time() // 60), outcome)] += 1

    def add(self, event: Event) -> None:
        self._queue.append(event)
        for listener in self._listeners:
            with contextlib.suppress(asyncio.QueueFull):
                listener.put_nowait(asdict(event))

    def _write(self, rows: list[dict], counts: dict) -> None:
        with self.db.begin() as tx:
            if rows:
                tx.execute(events.insert(), rows)
            for (minute, outcome), n in counts.items():
                where = (traffic.c.minute == minute) & (traffic.c.outcome == outcome)
                if not tx.execute(traffic.update().where(where).values(count=traffic.c.count + n)).rowcount:
                    tx.execute(traffic.insert().values(minute=minute, outcome=outcome, count=n))

    async def flush(self) -> None:
        async with self._writing:
            rows = []
            while self._queue:
                row = asdict(self._queue.popleft())
                row["evidence"] = json.dumps(row["evidence"])
                rows.append(row)
            counts, self._counts = dict(self._counts), Counter()
            if rows or counts:
                await asyncio.to_thread(self._write, rows, counts)

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            with contextlib.suppress(Exception):
                await self.flush()

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        await self.flush()

    # ---- live feed -------------------------------------------------------

    @contextlib.contextmanager
    def listen(self):
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._listeners.add(queue)
        try:
            yield queue
        finally:
            self._listeners.discard(queue)

    # ---- reading ---------------------------------------------------------

    def _rows(self, query) -> list[dict]:
        with self.db.connect() as db:
            return [dict(r._mapping) for r in db.execute(query)]

    def recent(
        self,
        limit: int = 100,
        kind: str | None = None,
        session: str | None = None,
        before: float | None = None,
        actions: tuple[str, ...] = (),
    ) -> list[dict]:
        query = select(events).order_by(events.c.ts.desc()).limit(limit)
        if kind:
            query = query.where(events.c.kind == kind)
        if session:
            query = query.where(events.c.session == session)
        if before:
            query = query.where(events.c.ts < before)
        if actions:
            query = query.where(events.c.action.in_(actions))
        rows = self._rows(query)
        for row in rows:
            row["evidence"] = json.loads(row["evidence"])
        return rows

    def summary(self, since: float) -> dict:
        stopping = events.c.action.in_(("blocked", "would_block"))
        kinds = self._rows(
            select(events.c.kind, events.c.action, func.count().label("n"))
            .where(events.c.ts >= since)
            .group_by(events.c.kind, events.c.action)
        )
        counts = self._rows(
            select(traffic.c.outcome, func.sum(traffic.c.count).label("n"))
            .where(traffic.c.minute >= int(since // 60))
            .group_by(traffic.c.outcome)
        )
        # subquery keeps "distinct records" portable across databases
        pairs = (
            select(events.c.object_type, events.c.object_id)
            .where(events.c.ts >= since, stopping, events.c.kind.in_(("foreign_read", "unproven_write")))
            .distinct()
            .subquery()
        )
        with self.db.connect() as db:
            records = db.execute(select(func.count()).select_from(pairs)).scalar() or 0
            sessions = (
                db.execute(
                    select(func.count(func.distinct(events.c.session))).where(events.c.ts >= since, stopping)
                ).scalar()
                or 0
            )
        minutes = self._rows(select(traffic).where(traffic.c.minute >= int(since // 60)).order_by(traffic.c.minute))
        by = {r["outcome"]: int(r["n"]) for r in counts}
        return {
            "requests": by.get("passed", 0) + by.get("stopped", 0),
            "stopped": by.get("stopped", 0),
            "records_protected": records,
            "sessions_flagged": sessions,
            "kinds": kinds,
            "minutes": minutes,
        }

    def leaks(self) -> list[dict]:
        """Endpoints that need an ownership or step check, worst first."""
        kinds = ("foreign_read", "unproven_write", "skipped_step", "repeat_use", "too_many_failures", "wrong_role")
        return self._rows(
            select(
                events.c.endpoint,
                events.c.kind,
                func.count().label("attempts"),
                func.count(func.distinct(events.c.object_id)).label("objects"),
                func.count(func.distinct(events.c.session)).label("sessions"),
                func.max(events.c.ts).label("last"),
            )
            .where(events.c.kind.in_(kinds))
            .group_by(events.c.endpoint, events.c.kind)
            .order_by(func.count().desc())
        )

    def clear(self) -> None:
        with self.db.begin() as tx:
            tx.execute(events.delete())
            tx.execute(traffic.delete())

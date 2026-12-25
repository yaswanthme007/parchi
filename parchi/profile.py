"""What normal traffic taught the guard. Plain JSON, so a person can read and edit it."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Profile:
    # "role|GET /x/{id}" pairs where this role's work is other people's records.
    custodians: list[str] = field(default_factory=list)
    # Endpoints whose replies never describe a person.
    public: list[str] = field(default_factory=list)
    # "POST /x|body.field" values that people type freely, so they need no slip.
    free_input: list[str] = field(default_factory=list)
    # {"endpoint", "object", "needs": [endpoint, ...], "seen": n}
    order: list[dict] = field(default_factory=list)
    # {"endpoint", "field", "seen": n}: each value works once per person
    once: list[dict] = field(default_factory=list)
    # {"endpoint", "limit": n, "seen": n}: failed tries in ten minutes
    failures: list[dict] = field(default_factory=list)
    # {"endpoint", "roles": [...], "seen": n}: only these kinds of account ever used it
    roles: list[dict] = field(default_factory=list)
    # {"role", "from", "to", "share", "seen"}: what each kind of user usually does next. For people to read.
    flows: list[dict] = field(default_factory=list)
    # Patterns that were nearly always true. Not enforced: a person decides.
    review: list[dict] = field(default_factory=list)
    trained_on: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.index()

    def index(self) -> None:
        """Lookup tables for the lists above. Call again after changing them."""
        self.custodian_set = set(self.custodians)
        self.public_set = set(self.public)
        self.free_set = set(self.free_input)
        self.order_by = {r["endpoint"]: r for r in self.order}
        self.role_by = {r["endpoint"]: r for r in self.roles}
        self.once_by: dict[str, list[str]] = {}
        for rule in self.once:
            self.once_by.setdefault(rule["endpoint"], []).append(rule["field"])
        self.failure_by = {r["endpoint"]: r["limit"] for r in self.failures}

    @classmethod
    def load(cls, folder: str) -> Profile:
        path = Path(folder) / "rules.json"
        if not path.exists():
            return cls()
        return cls(**json.loads(path.read_text(encoding="utf-8")))

    def save(self, folder: str) -> None:
        Path(folder).mkdir(parents=True, exist_ok=True)
        (Path(folder) / "rules.json").write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")

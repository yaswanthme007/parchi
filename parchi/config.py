"""Settings, read from a small YAML file and overridden by environment variables."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

Mode = Literal["observe", "shadow", "enforce"]


class Settings(BaseModel):
    upstream: str = "http://127.0.0.1:9000"
    openapi: str | None = None  # file path or URL; optional
    mode: Mode = "shadow"

    redis_url: str | None = None  # None keeps state in memory (single process)
    database_url: str = "sqlite:///parchi.db"
    profile_path: str = "profile"  # folder holding rules.json and sequence.npz
    trace_path: str | None = None  # where observe mode writes training traces

    # Keyed hashing of identity values, so personal data is never stored.
    hash_key: str = Field(default_factory=lambda: secrets.token_hex(16))
    admin_token: str | None = None
    session_cookie: str | None = None
    # Optional: check token signatures here too. Without it, a token is trusted once
    # the upstream app has issued it, or answered "who am I" for it.
    jwt_key: str | None = None
    jwt_algorithms: list[str] = ["HS256", "RS256"]
    # Trust X-Forwarded-For only when a known proxy sits in front.
    trust_forwarded_for: bool = False

    slip_ttl: int = 30 * 24 * 3600
    risk_half_life: float = 600.0
    throttle_at: float = 60.0
    revoke_at: float = 100.0
    revoke_seconds: int = 3600
    # What to do when a read is unproven and the reply names nobody.
    unclear_reads: Literal["allow", "block"] = "allow"
    # What to do if the guard's own state store is down.
    on_store_error: Literal["open", "closed"] = "closed"
    max_body: int = 1_000_000
    max_reply: int = 4_000_000
    timeout: float = 20.0


ENV_PREFIX = "PARCHI_"


def load(path: str | None = None) -> Settings:
    data: dict = {}
    path = path or os.environ.get("PARCHI_CONFIG")
    if path and Path(path).exists():
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    for name in Settings.model_fields:
        value = os.environ.get(ENV_PREFIX + name.upper())
        if value is not None and value != "":
            data[name] = value.split(",") if name == "jwt_algorithms" else value
    return Settings(**data)

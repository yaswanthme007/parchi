"""Builds a demo app and a guard inside one process, so runs are quick and repeatable."""

from __future__ import annotations

import httpx

from bench.shop_traffic import SHOP
from bench.traffic import TOWN, App
from parchi.app import Guard
from parchi.config import Settings
from parchi.openapi import ApiMap

APPS = {"shop": SHOP, "town": TOWN}


def make(app: App, mode: str = "enforce", profile: str | None = None, **options) -> tuple:
    backend = app.build()
    settings = Settings(
        upstream="http://app",
        mode=mode,
        profile_path=profile or f"profile/{app.name}",
        database_url="sqlite://",
        hash_key="bench-key",
        **options,
    )
    guard = Guard(settings, transport=httpx.ASGITransport(app=backend), api=ApiMap.from_spec(backend.openapi()))
    return backend, guard


def client_for(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://guard")

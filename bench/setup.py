"""Builds a portal and a guard inside one process, so runs are quick and repeatable."""

from __future__ import annotations

import httpx

from demo.portal import build
from parchi.app import Guard
from parchi.config import Settings
from parchi.openapi import ApiMap


def make(mode: str = "enforce", profile: str = "profile", **options) -> tuple:
    portal = build()
    settings = Settings(
        upstream="http://portal",
        mode=mode,
        profile_path=profile,
        database_url="sqlite://",
        hash_key="bench-key",
        **options,
    )
    guard = Guard(settings, transport=httpx.ASGITransport(app=portal), api=ApiMap.from_spec(portal.openapi()))
    return portal, guard


def client_for(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://guard")

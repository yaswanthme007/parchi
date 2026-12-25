"""Checks a running guard from outside: one honest person, one attacker, the console.

docker compose up -d --build --wait
python -m bench.smoke http://localhost:8080 http://localhost:8090 change-me
"""

from __future__ import annotations

import sys
import time

import httpx


def main(guard: str, console: str, token: str) -> None:
    with httpx.Client(base_url=guard, timeout=20) as http:
        login = http.post("/api/login", json={"username": "ravi1", "password": "demo-pass"})
        ravi = {"authorization": f"Bearer {login.json()['token']}"}
        mine = http.get("/api/me/records", headers=ravi).json()
        assert http.get(f"/api/records/{mine[0]['record_id']}", headers=ravi).status_code == 200
        assert http.get("/api/records/150", headers=ravi).status_code == 404
    time.sleep(2)
    with httpx.Client(base_url=console, headers={"authorization": f"Bearer {token}"}, timeout=20) as http:
        assert http.get("/api/summary").json()["stopped"] >= 1
        assert http.get("/api/findings").json()[0]["endpoint"] == "GET /api/records/{record_id}"
    assert httpx.get(f"{console}/api/events").status_code == 401
    print("Own record opened, stranger's record refused, console shows it and needs its token.")


if __name__ == "__main__":
    main(*sys.argv[1:4])

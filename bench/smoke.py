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
        mine = http.get("/api/me/orders", headers=ravi).json()
        assert http.get(f"/api/orders/{mine[0]['order_id']}", headers=ravi).status_code == 200
        assert http.get("/api/orders/1150", headers=ravi).status_code == 404
        # A learned rule, to show that the saved profile was loaded.
        http.get("/api/products", headers=ravi)
        order = http.post("/api/orders", json={"items": [{"product_id": 1}]}, headers=ravi).json()["order_id"]
        http.put(f"/api/orders/{order}/address", json={"address": "5 Lake Road"}, headers=ravi)
        assert http.post(f"/api/orders/{order}/confirm", headers=ravi).status_code == 409
    time.sleep(2)
    with httpx.Client(base_url=console, headers={"authorization": f"Bearer {token}"}, timeout=20) as http:
        assert http.get("/api/summary").json()["stopped"] >= 1
        found = [f["endpoint"] for f in http.get("/api/findings").json()]
        assert "GET /api/orders/{order_id}" in found
    assert httpx.get(f"{console}/api/events").status_code == 401
    print(
        "Own order opened, stranger's refused, unpaid order stopped. The console shows it and needs its token."
    )


if __name__ == "__main__":
    main(*sys.argv[1:4])

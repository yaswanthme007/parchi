"""Ways an attacker might try to get around the guard."""

import pytest

from demo.data import person

from .conftest import world

SECRET = person(9)["pan"]


@pytest.mark.parametrize(
    "disguise",
    [
        "/api/records/{id}/",
        "/api/records/{encoded}",
        "/api/records/0{id}",
        "/api/records/{id}?record_id={mine}",
        "/api/records/{id}?x=1&x=2",
        "/api/./records/{id}",
        "/api/records/{mine}/../{id}",
        "//api/records/{id}",
        "/api/records/%20{id}",
        "/api/records/{id}%00",
        "/API/records/{id}",
    ],
)
def test_disguised_links(run, disguise):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            await w.http.get("/api/me/records", headers=ravi)
            target = str(w.records_of(9)[0])
            encoded = "".join(f"%{ord(c):02x}" for c in target)
            path = disguise.format(id=target, encoded=encoded, mine=w.records_of(0)[0])
            reply = await w.http.get(path, headers=ravi, follow_redirects=True)
            assert SECRET not in reply.text and person(9)["name"] not in reply.text

    run(go())


def test_method_and_header_tricks(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            path = f"/api/records/{w.records_of(9)[0]}"
            tricks = [
                {"x-http-method-override": "GET"},
                {"x-original-url": "/api/me"},
                {"x-forwarded-for": "127.0.0.1"},
                {"accept-encoding": "gzip"},
                {"range": "bytes=0-400"},
            ]
            for extra in tricks:
                fresh = await w.sign_in(0)
                reply = await w.http.get(path, headers={**fresh, **extra})
                assert reply.status_code != 200 and SECRET not in reply.text
            lower = {"authorization": ravi["authorization"].replace("Bearer", "bearer")}
            assert SECRET not in (await w.http.get(path, headers=lower)).text

    run(go())


def test_lower_case_pan_and_list_tricks(run):
    async def go():
        async with world() as w:
            for body in ({"pan": SECRET.lower()}, {"PAN": SECRET, "pan": SECRET}, {"pan": SECRET, "x": {"pan": "A"}}):
                ravi = await w.sign_in(0)
                reply = await w.http.post("/api/tax/summary", json=body, headers=ravi)
                assert reply.status_code != 200, body

    run(go())


def test_wrong_content_type_does_not_hide_the_body(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            for kind in ("text/plain", "application/json; charset=utf-8", "", "application/vnd.api+json"):
                headers = {**ravi, "content-type": kind}
                body = f'{{"pan": "{SECRET}"}}'.encode()
                reply = await w.http.post("/api/tax/summary", content=body, headers=headers)
                assert SECRET not in reply.text or reply.status_code == 422, kind

    run(go())


def test_waiting_between_reads_does_not_help(run):
    async def go():
        async with world() as w:
            for n in range(5, 15):  # one record per session, never fast enough for a rate limit
                ravi = await w.sign_in(0)
                reply = await w.http.get(f"/api/records/{w.records_of(n)[0]}", headers=ravi)
                assert reply.status_code == 404

    run(go())


def test_two_equal_keys_are_refused(run):
    async def go():
        async with world() as w:
            headers = {**await w.sign_in(0), "content-type": "application/json"}
            body = f'{{"pan": "{person(0)["pan"]}", "pan": "{SECRET}"}}'.encode()
            assert (await w.http.post("/api/tax/summary", content=body, headers=headers)).status_code == 400

    run(go())


def test_ids_in_lists_and_forms_are_read():
    from parchi.openapi import ApiMap
    from parchi.proxy import read_body
    from parchi.refs import in_request

    endpoint, _ = ApiMap().match("POST", "/orders/cancel")
    for raw, kind in (
        (b'[{"order_id": 9}]', "application/json"),
        (b"order_id=9&a=1", "application/x-www-form-urlencoded"),
    ):
        refs = in_request(ApiMap(), endpoint, {}, [], read_body(raw, kind))
        assert [(r.type, r.value) for r in refs] == [("order", "9")]

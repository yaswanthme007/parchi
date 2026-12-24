"""Reading and changing other people's records."""

import pytest

from demo.data import person

from .conftest import world


def test_portal_really_is_broken_without_the_guard(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0, w.direct)
            other = w.records_of(9)[0]
            reply = await w.direct.get(f"/api/records/{other}", headers=ravi)
            assert reply.status_code == 200
            assert reply.json()["pan"] == person(9)["pan"]

    run(go())


def test_changing_the_id_shows_nothing(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            await w.http.get("/api/me/records", headers=ravi)
            other = w.records_of(9)[0]
            blocked = await w.http.get(f"/api/records/{other}", headers=ravi)
            missing = await w.http.get("/api/records/999999", headers=ravi)
            assert blocked.status_code == missing.status_code == 404
            assert person(9)["pan"] not in blocked.text
            event = (await w.events(kind="foreign_read"))[0]
            assert event["action"] == "blocked"
            assert event["object_id"] == str(other)
            assert "pan" in event["evidence"]["foreign_fields"]

    run(go())


def test_own_record_opens_from_the_list_and_from_a_bookmark(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            mine = w.records_of(0)
            # No list first: the reply itself shows the record is his.
            assert (await w.http.get(f"/api/records/{mine[0]}", headers=ravi)).status_code == 200
            await w.http.get("/api/me/records", headers=ravi)
            assert (await w.http.get(f"/api/records/{mine[1]}", headers=ravi)).status_code == 200
            assert not await w.events(actions=("blocked", "would_block"))

    run(go())


def test_family_can_open_a_shared_record_but_not_change_it(run):
    async def go():
        async with world() as w:
            priya = await w.sign_in(1)
            shared = (await w.http.get("/api/me/shared", headers=priya)).json()[0]["record_id"]
            assert (await w.http.get(f"/api/records/{shared}", headers=priya)).status_code == 200
            change = await w.http.put(f"/api/records/{shared}/address", json={"address": "9 New Road"}, headers=priya)
            assert change.status_code == 404

    run(go())


def test_id_hidden_in_the_request_body(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            own = await w.http.post("/api/tax/summary", json={"pan": person(0)["pan"]}, headers=ravi)
            swapped = await w.http.post("/api/tax/summary", json={"pan": person(9)["pan"]}, headers=ravi)
            assert own.status_code == 200
            assert swapped.status_code == 404
            assert person(9)["bank_account"] not in swapped.text

    run(go())


def test_unproven_change_never_reaches_the_app(run):
    async def go():
        async with world() as w:
            ravi, owner = await w.sign_in(0), await w.sign_in(9, w.direct)
            other = w.records_of(9)[0]
            before = (await w.direct.get(f"/api/records/{other}", headers=owner)).json()["address"]
            reply = await w.http.put(f"/api/records/{other}/address", json={"address": "1 Attacker Road"}, headers=ravi)
            after = (await w.direct.get(f"/api/records/{other}", headers=owner)).json()["address"]
            assert reply.status_code == 404
            assert before == after

    run(go())


def test_owner_can_change_a_record_without_opening_it_first(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            url = f"/api/records/{w.records_of(0)[0]}/address"
            assert (await w.http.put(url, json={"address": "5 Lake Road"}, headers=ravi)).status_code == 200

    run(go())


def test_staff_can_do_their_job(run):
    async def go():
        async with world() as w:
            clerk = await w.sign_in(60)
            rows = (await w.http.get("/api/staff/queue", headers=clerk)).json()
            for row in rows[:6]:
                assert (await w.http.get(f"/api/records/{row['record_id']}", headers=clerk)).status_code == 200
            url = f"/api/records/{rows[0]['record_id']}/address"
            assert (await w.http.put(url, json={"address": "7 Hill View"}, headers=clerk)).status_code == 200

    run(go())


def test_putting_a_victims_details_in_your_own_profile_does_not_help(run):
    async def go():
        async with world() as w:
            from parchi.identity import Fact

            victim = await w.sign_in(9)
            await w.http.get("/api/me", headers=victim)
            ids = w.guard.engine.identities
            await ids.learn("5001", [Fact("pan", person(9)["pan"].lower()), Fact("phone", person(9)["phone"])])
            ravi = await w.sign_in(0)
            await w.http.get("/api/me", headers=ravi)
            other = w.records_of(9)[0]
            assert (await w.http.get(f"/api/records/{other}", headers=ravi)).status_code == 404

    run(go())


def test_forged_token_earns_no_slips_and_cannot_lock_out_the_real_user(run):
    async def go():
        import jwt

        async with world() as w:
            forged = {"authorization": "Bearer " + jwt.encode({"sub": "5001", "role": "clerk"}, "wrong" * 8)}
            for rid in range(101, 130):
                assert (await w.http.get(f"/api/records/{rid}", headers=forged)).status_code in (401, 429)
            ravi = await w.sign_in(0)
            assert (await w.http.get(f"/api/records/{w.records_of(0)[0]}", headers=ravi)).status_code == 200

    run(go())


def test_bulk_reading_ends_the_session(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            codes = [
                (await w.http.get(f"/api/records/{rid}", headers=ravi)).status_code
                for rid in [r for n in range(5, 12) for r in w.records_of(n)]
            ]
            assert set(codes) <= {401, 404, 429}
            assert codes[-1] == 401  # not just slowed down: ended
            fresh = await w.sign_in(0)  # signing in again works
            assert (await w.http.get("/api/me/records", headers=fresh)).status_code == 200

    run(go())


@pytest.mark.parametrize("mode", ["observe", "shadow"])
def test_watching_modes_change_nothing(run, mode):
    async def go():
        async with world(mode) as w:
            ravi = await w.sign_in(0)
            reply = await w.http.get(f"/api/records/{w.records_of(9)[0]}", headers=ravi)
            assert reply.status_code == 200
            events = await w.events(kind="foreign_read")
            assert [e["action"] for e in events] == (["would_block"] if mode == "shadow" else [])

    run(go())


def test_seeing_a_blocked_reply_in_shadow_mode_does_not_earn_a_slip(run):
    async def go():
        async with world("shadow") as w:
            ravi = await w.sign_in(0)
            other = w.records_of(9)[0]
            for _ in range(2):
                await w.http.get(f"/api/records/{other}", headers=ravi)
            assert len(await w.events(kind="foreign_read")) == 2

    run(go())


def test_a_slowed_down_session_can_still_open_its_own_records(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            await w.http.get("/api/me/records", headers=ravi)
            for n in (8, 9):
                await w.http.get(f"/api/records/{w.records_of(n)[0]}", headers=ravi)
            assert (await w.http.get(f"/api/records/{w.records_of(10)[0]}", headers=ravi)).status_code == 429
            assert (await w.http.get(f"/api/records/{w.records_of(0)[0]}", headers=ravi)).status_code == 200

    run(go())

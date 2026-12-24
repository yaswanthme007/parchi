"""Skipping steps, reusing codes and guessing OTPs. All limits here were learned, not written."""

import asyncio

from .conftest import world


async def new_application(w, who):
    reply = await w.http.post("/api/applications", json={"service_id": 5}, headers=who)
    base = f"/api/applications/{reply.json()['application_id']}"
    await w.http.post(base + "/documents", json={"title": "Form"}, headers=who)
    return base


def test_confirm_without_paying_is_stopped(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            base = await new_application(w, ravi)
            assert (await w.http.post(base + "/confirm", headers=ravi)).status_code == 409
            assert (await w.http.get(base, headers=ravi)).json()["status"] == "Draft"
            assert (await w.http.post(base + "/pay", headers=ravi)).status_code == 200
            assert (await w.http.post(base + "/confirm", headers=ravi)).status_code == 200
            assert (await w.http.post(base + "/confirm", headers=ravi)).status_code == 200  # double click

    run(go())


def test_code_works_once_even_when_sent_twice_at_the_same_moment(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            base = await new_application(w, ravi)
            send = lambda: w.http.post(base + "/waiver", json={"code": "RELIEF01A"}, headers=ravi)  # noqa: E731
            codes = sorted(r.status_code for r in await asyncio.gather(send(), send(), send()))
            assert codes == [200, 409, 409]
            other = await w.http.post(base + "/waiver", json={"code": "RELIEF01B"}, headers=ravi)
            assert other.status_code == 200

    run(go())


def test_code_the_app_refused_can_be_tried_again(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            base = await new_application(w, ravi)
            for _ in range(2):
                reply = await w.http.post(base + "/waiver", json={"code": "WRONG"}, headers=ravi)
                assert reply.status_code == 422

    run(go())


def test_otp_guessing_is_cut_off_but_typos_are_not(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            await w.http.post("/api/otp/request", headers=ravi)
            for _ in range(3):
                assert (await w.http.post("/api/otp/verify", json={"code": "x"}, headers=ravi)).status_code == 422
            code = w.portal.state.otps[5001]
            assert (await w.http.post("/api/otp/verify", json={"code": code}, headers=ravi)).status_code == 200

            await w.http.post("/api/otp/request", headers=ravi)
            codes = [
                (await w.http.post("/api/otp/verify", json={"code": f"n{i}"}, headers=ravi)).status_code
                for i in range(20)
            ]
            assert codes[-1] in (401, 429)
            assert codes.count(422) <= w.guard.engine.profile.failure_by["POST /api/otp/verify"]

    run(go())


def test_signing_in_again_does_not_reset_the_guess_count(run):
    async def go():
        async with world() as w:
            served = 0
            for _ in range(6):
                ravi = await w.sign_in(0)
                for i in range(4):
                    reply = await w.http.post("/api/otp/verify", json={"code": f"n{i}"}, headers=ravi)
                    served += reply.status_code == 422
            assert served <= w.guard.engine.profile.failure_by["POST /api/otp/verify"]

    run(go())


def test_refreshing_the_same_pages_all_day_is_fine(run):
    async def go():
        async with world() as w:
            ravi = await w.sign_in(0)
            paths = ["/api/me", "/api/services", f"/api/records/{w.records_of(0)[0]}", "/api/me/records"]
            for i in range(200):
                assert (await w.http.get(paths[i % 4], headers=ravi)).status_code == 200

    run(go())

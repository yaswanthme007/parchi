"""Nilgaon town portal: a small, fictional API with real kinds of mistakes in it.

Each planted flaw is marked FLAW. Everything else is written the way it should be.
Never deploy this without a guard, and never put real data in it.
"""

from __future__ import annotations

import os

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from . import data
from .backend import Backend, Code
from .data import applications, people, records, services, shares, waivers


class Address(BaseModel):
    address: str = Field(min_length=3, max_length=160)


class Pan(BaseModel):
    pan: str = Field(min_length=10, max_length=10)


class NewApplication(BaseModel):
    service_id: int


class Document(BaseModel):
    title: str = Field(max_length=80)


class Share(BaseModel):
    with_citizen_id: int


def build(database_url: str = "sqlite://") -> FastAPI:
    base = Backend("Nilgaon town portal (fictional)", data.create(database_url), people, "citizen_id")
    app, one, many, write, me = base.app, base.one, base.many, base.write, base.me

    async def clerk(user: dict = Depends(me)) -> dict:
        if user["role"] != "clerk":
            raise HTTPException(403, "Staff only.")
        return user

    def my_application(application_id: int, user: dict) -> dict:
        row = one(select(applications).where(applications.c.application_id == application_id))
        if not row or row["citizen_id"] != user["citizen_id"]:
            raise HTTPException(404, "Application not found.")
        return row

    def full(record: dict) -> dict:
        owner = one(select(people).where(people.c.citizen_id == record["citizen_id"]))
        return {
            **record,
            "holder_name": owner["name"],
            "pan": owner["pan"],
            "phone": owner["phone"],
            "bank_account": owner["bank_account"],
        }

    base.add_sign_in()

    @app.get("/api/me")
    async def profile(user: dict = Depends(me)):
        return {k: user[k] for k in ("citizen_id", "username", "name", "email", "phone", "pan")}

    # ---- records ---------------------------------------------------------

    @app.get("/api/me/records")
    async def my_records(user: dict = Depends(me)):
        return many(
            select(records.c.record_id, records.c.kind, records.c.status).where(
                records.c.citizen_id == user["citizen_id"]
            )
        )

    @app.get("/api/me/shared")
    async def shared_with_me(user: dict = Depends(me)):
        return many(
            select(records.c.record_id, records.c.kind, people.c.name.label("holder_name"), records.c.citizen_id)
            .join(shares, shares.c.record_id == records.c.record_id)
            .join(people, people.c.citizen_id == records.c.citizen_id)
            .where(shares.c.with_citizen_id == user["citizen_id"])
        )

    @app.get("/api/records/{record_id}")
    async def record(record_id: int, user: dict = Depends(me)):
        row = one(select(records).where(records.c.record_id == record_id))
        if not row:
            raise HTTPException(404, "Record not found.")
        return full(row)  # FLAW 1: never asks whether this record belongs to `user`

    @app.put("/api/records/{record_id}/address")
    async def change_address(record_id: int, form: Address, user: dict = Depends(me)):
        # FLAW 2: anyone signed in can change anyone's address
        done = write(update(records).where(records.c.record_id == record_id).values(address=form.address))
        if not done.rowcount:
            raise HTTPException(404, "Record not found.")
        return {"record_id": record_id, "address": form.address}

    @app.post("/api/records/{record_id}/shares", status_code=201)
    async def share(record_id: int, form: Share, user: dict = Depends(me)):
        row = one(select(records).where(records.c.record_id == record_id))
        if not row or row["citizen_id"] != user["citizen_id"]:
            raise HTTPException(404, "Record not found.")
        if not one(select(people.c.citizen_id).where(people.c.citizen_id == form.with_citizen_id)):
            raise HTTPException(422, "No such citizen.")
        match = (shares.c.record_id == record_id) & (shares.c.with_citizen_id == form.with_citizen_id)
        if not one(select(shares).where(match)):
            write(shares.insert().values(record_id=record_id, with_citizen_id=form.with_citizen_id))
        return {"record_id": record_id, "shared": True}

    @app.post("/api/tax/summary")
    async def tax_summary(form: Pan, user: dict = Depends(me)):
        row = one(select(people).where(people.c.pan == form.pan.upper()))
        if not row:
            raise HTTPException(404, "PAN not found.")
        # FLAW 3: the PAN comes from the request, not from the signed-in person
        return {k: row[k] for k in ("pan", "name", "email", "phone", "bank_account", "income")}

    # ---- services and applications ---------------------------------------

    @app.get("/api/services")
    async def all_services(user: dict = Depends(me)):
        return many(select(services))

    @app.get("/api/services/{service_id}")
    async def one_service(service_id: int, user: dict = Depends(me)):
        row = one(select(services).where(services.c.service_id == service_id))
        if not row:
            raise HTTPException(404, "Service not found.")
        return row

    @app.get("/api/me/applications")
    async def my_applications(user: dict = Depends(me)):
        return many(select(applications).where(applications.c.citizen_id == user["citizen_id"]))

    @app.post("/api/applications", status_code=201)
    async def apply(form: NewApplication, user: dict = Depends(me)):
        service = one(select(services).where(services.c.service_id == form.service_id))
        if not service:
            raise HTTPException(422, "No such service.")
        values = {
            "citizen_id": user["citizen_id"],
            "service_id": form.service_id,
            "fee_due": service["fee"],
            "documents": 0,
            "status": "Draft",
        }
        new_id = write(applications.insert().values(**values)).inserted_primary_key[0]
        return {"application_id": new_id, **values}

    @app.get("/api/applications/{application_id}")
    async def application(application_id: int, user: dict = Depends(me)):
        return my_application(application_id, user)

    @app.post("/api/applications/{application_id}/documents")
    async def add_document(application_id: int, form: Document, user: dict = Depends(me)):
        row = my_application(application_id, user)
        write(
            update(applications)
            .where(applications.c.application_id == application_id)
            .values(documents=applications.c.documents + 1)
        )
        return {**row, "documents": row["documents"] + 1}

    @app.post("/api/applications/{application_id}/waiver")
    async def use_waiver(application_id: int, form: Code, user: dict = Depends(me)):
        row = my_application(application_id, user)
        match = (waivers.c.code == form.code.upper()) & (waivers.c.citizen_id == user["citizen_id"])
        if not one(select(waivers).where(match)):
            raise HTTPException(422, "This code is not valid for you.")
        # FLAW 4: the code is never marked as used
        due = max(0, row["fee_due"] - 60)
        write(update(applications).where(applications.c.application_id == application_id).values(fee_due=due))
        return {**row, "fee_due": due}

    @app.post("/api/applications/{application_id}/pay")
    async def pay(application_id: int, user: dict = Depends(me)):
        row = my_application(application_id, user)
        write(
            update(applications).where(applications.c.application_id == application_id).values(fee_due=0, status="Paid")
        )
        return {**row, "fee_due": 0, "status": "Paid"}

    @app.post("/api/applications/{application_id}/confirm")
    async def confirm(application_id: int, user: dict = Depends(me)):
        row = my_application(application_id, user)
        # FLAW 5: never checks that the fee was paid
        write(update(applications).where(applications.c.application_id == application_id).values(status="Issued"))
        return {**row, "status": "Issued"}

    base.add_otp()  # FLAW 6: no limit on wrong guesses

    # ---- staff -----------------------------------------------------------

    @app.get("/api/staff/queue")
    async def queue(page: int = 1, user: dict = Depends(clerk)):
        return many(
            select(
                records.c.record_id,
                records.c.kind,
                records.c.status,
                records.c.citizen_id,
                people.c.name.label("holder_name"),
            )
            .join(people, people.c.citizen_id == records.c.citizen_id)
            .order_by(records.c.record_id)
            .limit(20)
            .offset(20 * (max(page, 1) - 1))
        )

    return app


def create_app() -> FastAPI:
    """For `uvicorn --factory demo.portal:create_app`."""
    return build(os.environ.get("PORTAL_DATABASE_URL", "sqlite://"))

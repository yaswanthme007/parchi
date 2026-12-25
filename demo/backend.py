"""What both demo apps need: a database, signing in, and one-time passwords."""

from __future__ import annotations

import os
import secrets
import time

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Table, select

from . import data


class Login(BaseModel):
    username: str = Field(max_length=60)
    password: str = Field(max_length=100)


class Code(BaseModel):
    code: str = Field(max_length=20)


class Backend:
    """Wraps a FastAPI app. `people` is the accounts table and `key` its primary key column."""

    def __init__(self, title: str, db, people: Table, key: str) -> None:
        self.app = FastAPI(title=title, version="1.0.0")
        self.db = self.app.state.db = db
        self.otps: dict[int, str] = {}
        self.app.state.otps = self.otps
        self.app.state.pick_otp = lambda: secrets.randbelow(10_000)
        self.people, self.key = people, key
        self._secret = os.environ.get("PORTAL_KEY") or secrets.token_hex(32)

    def one(self, query) -> dict | None:
        with self.db.connect() as c:
            row = c.execute(query).first()
        return dict(row._mapping) if row else None

    def many(self, query) -> list[dict]:
        with self.db.connect() as c:
            return [dict(r._mapping) for r in c.execute(query)]

    def write(self, statement):
        with self.db.begin() as c:
            return c.execute(statement)

    async def me(self, authorization: str = Header(default="")) -> dict:
        try:
            claims = jwt.decode(authorization.removeprefix("Bearer "), self._secret, algorithms=["HS256"])
        except jwt.PyJWTError:
            raise HTTPException(401, "Sign in first.") from None
        user = self.one(select(self.people).where(self.people.c[self.key] == int(claims["sub"])))
        if not user:
            raise HTTPException(401, "Sign in first.")
        return user

    def add_sign_in(self) -> None:
        @self.app.post("/api/login")
        async def login(form: Login):
            user = self.one(select(self.people).where(self.people.c.username == form.username.lower()))
            salt = f"{user['name'].split()[0]}{user[self.key] - 5000}".lower() if user else "nobody"
            if not user or not secrets.compare_digest(user["password"], data.hash_password(form.password, salt)):
                raise HTTPException(401, "Wrong username or password.")
            now = int(time.time())
            claims = {
                "sub": str(user[self.key]),
                "role": user["role"],
                "name": user["name"],
                "iat": now,
                "exp": now + 8 * 3600,
                "jti": secrets.token_hex(6),
            }
            token = jwt.encode(claims, self._secret, algorithm="HS256")
            return {"token": token, "name": user["name"], "role": user["role"]}

    def add_otp(self) -> None:
        @self.app.post("/api/otp/request")
        async def request_otp(user: dict = Depends(self.me)):
            self.otps[user[self.key]] = f"{self.app.state.pick_otp():04d}"
            return {"sent": True, "to": "******" + user["phone"][-4:]}

        @self.app.post("/api/otp/verify")
        async def verify_otp(form: Code, user: dict = Depends(self.me)):
            # FLAW: no limit on wrong guesses
            if not secrets.compare_digest(self.otps.get(user[self.key], "none"), form.code):
                raise HTTPException(422, "Wrong code.")
            del self.otps[user[self.key]]
            return {"verified": True}

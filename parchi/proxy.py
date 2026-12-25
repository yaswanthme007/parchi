"""The reverse proxy. It buffers JSON replies, judges them, and streams everything else."""

from __future__ import annotations

import json
import time
from collections import deque
from urllib.parse import parse_qsl

import httpx
import jwt
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from .config import Settings
from .engine import Call, Engine
from .events import EventLog
from .identity import Caller, caller_from_token
from .refs import issued_by
from .store import StoreError
from .trace import Tracer

HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "accept-encoding",
}
# httpx has already decoded the body, so these no longer describe it.
STALE = HOP | {"content-encoding", "etag"}

MESSAGES = {
    401: "Your session has ended. Sign in again.",
    403: "Your account cannot do this.",
    404: "Not found.",
    409: "This step is not available yet.",
    429: "Too many tries. Wait a few minutes and try again.",
}


def _no_repeats(pairs: list[tuple[str, object]]) -> dict:
    """Parsers disagree on which of two equal keys counts, so a body with both could mean two things."""
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("repeated key")
    return out


def read_body(raw: bytes, content_type: str):
    """The body as data, whatever the client calls it. Some apps ignore the content type too."""
    if not raw:
        return None
    if "x-www-form-urlencoded" in content_type:
        pairs = parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True)
        return {name: [v for n, v in pairs if n == name] for name, _ in pairs}
    if "json" in content_type or raw.lstrip()[:1] in (b"{", b"["):
        return json.loads(raw, object_pairs_hook=_no_repeats)
    return None


class Proxy:
    def __init__(
        self, settings: Settings, engine: Engine, log: EventLog, client: httpx.AsyncClient, tracer: Tracer | None = None
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.log = log
        self.client = client
        self.tracer = tracer
        self.timings: deque[float] = deque(maxlen=5000)  # milliseconds spent in the guard itself

    def identify(self, request: Request) -> tuple[Caller, str | None]:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        token = token.strip() if scheme.lower() == "bearer" else ""
        if not token and self.settings.session_cookie:
            token = request.cookies.get(self.settings.session_cookie, "")
        if token:
            return caller_from_token(token), token
        address = request.client.host if request.client else "unknown"
        if self.settings.trust_forwarded_for:
            address = request.headers.get("x-forwarded-for", address).split(",")[-1].strip()
        name = f"visitor:{address}"
        return Caller(name, name, "visitor", signed_in=False), None

    async def _check_signature(self, caller: Caller, token: str | None) -> None:
        if not (token and self.settings.jwt_key):
            return
        try:
            jwt.decode(
                token, self.settings.jwt_key, algorithms=self.settings.jwt_algorithms, options={"verify_aud": False}
            )
        except jwt.PyJWTError:
            return
        await self.engine.vouch(caller)

    async def handle(self, request: Request) -> Response:
        started = time.perf_counter()
        # raw_path keeps %2F as it was sent; any mount prefix is removed.
        path = request.scope.get("raw_path", request.url.path.encode()).decode("latin-1").split("?")[0]
        prefix = request.scope.get("root_path", "")
        if prefix and path.startswith(prefix):
            path = path[len(prefix) :] or "/"
        if ".." in path.split("/") or "//" in path:
            return JSONResponse({"detail": "Bad path."}, 400)

        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > self.settings.max_body:
                return JSONResponse({"detail": "Request is too large."}, 413)
        try:
            body = read_body(raw, request.headers.get("content-type", ""))
        except ValueError:
            return JSONResponse({"detail": "Request body could not be read."}, 400)

        headers = [(k, v) for k, v in request.headers.items() if k not in HOP]
        waited = 0.0

        async def send(method: str, target: str, content: bytes, query: str) -> httpx.Response:
            nonlocal waited
            begin = time.perf_counter()
            url = httpx.URL(self.settings.upstream.rstrip("/") + target, query=query.encode() or None)
            built = self.client.build_request(method, url, headers=headers, content=content)
            reply = await self.client.send(built, stream=True)
            waited += time.perf_counter() - begin
            return reply

        async def look(target: str) -> tuple[int, object]:
            nonlocal waited
            reply = await send("GET", target, b"", "")
            begin = time.perf_counter()
            await reply.aread()
            waited += time.perf_counter() - begin
            try:
                return reply.status_code, reply.json()
            except ValueError:
                return reply.status_code, None

        call: Call | None = None
        try:
            caller, token = self.identify(request)
            await self._check_signature(caller, token)
            query = parse_qsl(request.url.query, keep_blank_values=True)
            call = await self.engine.open_call(caller, request.method, path, query, body)
            await self.engine.before(call, look)
        except StoreError:
            if self.settings.on_store_error == "closed":
                return JSONResponse({"detail": "Protection is unavailable. Try again shortly."}, 503)
            call = None
        except httpx.HTTPError:
            return JSONResponse({"detail": "The app did not answer."}, 502)
        if call and call.stop:
            return self._finish(call, self._refusal(call), started, waited)

        try:
            reply = await send(request.method, path, raw, request.url.query)
        except httpx.HTTPError:
            return JSONResponse({"detail": "The app did not answer."}, 502)

        kind = reply.headers.get("content-type", "")
        size = int(reply.headers.get("content-length") or 0)
        readable = "json" in kind and size <= self.settings.max_reply
        out_headers = [(k, v) for k, v in reply.headers.multi_items() if k not in STALE]
        content, parsed = b"", None
        if readable:
            begin = time.perf_counter()
            content = await reply.aread()
            waited += time.perf_counter() - begin
            if len(content) <= self.settings.max_reply:
                try:
                    parsed = json.loads(content)
                except ValueError:
                    parsed = None

        if call:
            try:
                await self.engine.after(call, reply.status_code, parsed, look)
            except StoreError:
                if self.settings.on_store_error == "closed":
                    await reply.aclose()
                    return JSONResponse({"detail": "Protection is unavailable. Try again shortly."}, 503)
            if self.tracer:
                pairs = [p for _, ids in issued_by(self.engine.api, call.endpoint, parsed) for p in ids]
                self.tracer.write(call, reply.status_code, pairs)
            if call.stop or call.masked:
                await reply.aclose()
                return self._finish(call, self._refusal(call), started, waited)

        if readable:
            response: Response = Response(content, reply.status_code)
        else:
            response = StreamingResponse(
                reply.aiter_bytes(), reply.status_code, background=BackgroundTask(reply.aclose)
            )
        length = response.headers.get("content-length")
        response.raw_headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in out_headers]
        if length:
            response.headers["content-length"] = length
        return self._finish(call, response, started, waited)

    @staticmethod
    def _refusal(call: Call) -> Response:
        status = call.refused or 404
        reply = JSONResponse({"detail": MESSAGES.get(status, "Not available.")}, status)
        if status == 429:
            reply.headers["retry-after"] = "300"
        return reply

    def _finish(self, call: Call | None, response: Response, started: float, waited: float) -> Response:
        if call:
            for event in call.events:
                self.log.add(event)
            self.log.count("stopped" if call.stop else "passed")
        self.timings.append((time.perf_counter() - started - waited) * 1000)
        return response

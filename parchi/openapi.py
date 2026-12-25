"""Endpoint map: from an OpenAPI file when there is one, by shape when there is not."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import yaml

from .names import is_version, looks_like_id, ref_type, resource_of, snake

SELF_PATHS = {"me", "whoami", "self"}


@dataclass(frozen=True)
class Endpoint:
    method: str
    template: str
    segments: tuple[str, ...]
    known: bool = True

    @property
    def name(self) -> str:
        return f"{self.method} {self.template}"

    @property
    def resource(self) -> str:
        return resource_of(list(self.segments))


def split(path: str) -> list[str]:
    return [s for s in path.split("/") if s]


@dataclass
class ApiMap:
    endpoints: list[Endpoint] = field(default_factory=list)
    # Parameter names that identify objects, and what they identify.
    param_types: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._by_shape: dict[tuple[str, int], list[Endpoint]] = {}
        for e in self.endpoints:
            self._by_shape.setdefault((e.method, len(e.segments)), []).append(e)
        # Literal segments win over parameters: /users/me before /users/{id}.
        for group in self._by_shape.values():
            group.sort(key=lambda e: [s.startswith("{") for s in e.segments])

    @classmethod
    def from_spec(cls, spec: dict) -> ApiMap:
        base = ""
        if spec.get("basePath"):
            base = spec["basePath"].rstrip("/")
        elif spec.get("servers"):
            url = spec["servers"][0].get("url", "")
            base = ("/" + url.split("://", 1)[1].partition("/")[2]) if "://" in url else url
            base = base.rstrip("/")
        endpoints, types = [], {}
        for path, item in (spec.get("paths") or {}).items():
            segments = tuple(split(base + path))
            for i, segment in enumerate(segments):
                if segment.startswith("{"):
                    name = snake(segment[1:-1])
                    if name != "id":
                        types.setdefault(name, ref_type(name, list(segments[:i])))
            for method in item:
                if method.upper() in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}:
                    endpoints.append(Endpoint(method.upper(), "/" + "/".join(segments), segments))
        return cls(endpoints, types)

    @classmethod
    def load(cls, source: str | None) -> ApiMap:
        if not source:
            return cls()
        if source.startswith(("http://", "https://")):
            text = httpx.get(source, timeout=10).raise_for_status().text
        else:
            text = Path(source).read_text(encoding="utf-8")
        spec = json.loads(text) if text.lstrip().startswith("{") else yaml.safe_load(text)
        return cls.from_spec(spec)

    def match(self, method: str, path: str) -> tuple[Endpoint, dict[str, str]]:
        parts = split(path)
        for endpoint in self._by_shape.get((method, len(parts)), ()):
            params = {}
            for want, got in zip(endpoint.segments, parts):
                if want.startswith("{"):
                    params[want[1:-1]] = got
                elif want != got:
                    break
            else:
                return endpoint, params
        return self._guess(method, parts)

    @staticmethod
    def _guess(method: str, parts: list[str]) -> tuple[Endpoint, dict[str, str]]:
        segments, params = [], {}
        for part in parts:
            if looks_like_id(part) and not is_version(part) and segments:
                name = f"{resource_of(segments)}_id"
                while name in params:
                    name += "_2"
                params[name] = part
                segments.append("{" + name + "}")
            else:
                segments.append(part)
        return Endpoint(method, "/" + "/".join(segments), tuple(segments), known=False), params

    def who_am_i(self) -> Endpoint | None:
        """The endpoint that tells a signed-in person about themselves, such as GET /me."""
        for endpoint in self.endpoints:
            if endpoint.method == "GET" and endpoint.segments and endpoint.segments[-1].lower() in SELF_PATHS:
                return endpoint
        return None

    def shows(self, endpoint: Endpoint, kind: str) -> bool:
        """Whether this endpoint's whole reply is one object of this kind."""
        last = endpoint.segments[-1] if endpoint.segments else ""
        return last.startswith("{") and ref_type(last[1:-1], list(endpoint.segments[:-1])) == kind

    def reader_of(self, kind: str) -> Endpoint | None:
        """The GET endpoint that shows one object of this kind, for a look before a write."""
        for endpoint in self.endpoints:
            params = [s for s in endpoint.segments if s.startswith("{")]
            if (
                endpoint.method == "GET"
                and len(params) == 1
                and endpoint.segments[-1] == params[0]
                and ref_type(params[0][1:-1], list(endpoint.segments[:-1])) == kind
            ):
                return endpoint
        return None

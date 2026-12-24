"""Finding object references in requests, and the IDs a reply hands out."""

from __future__ import annotations

from dataclasses import dataclass

from .identity import STRONG
from .names import hard_to_guess, ref_type, resource_of, snake
from .openapi import ApiMap, Endpoint

MAX_ISSUED = 500
PERSONAL = set(STRONG.values())  # types whose value is itself personal data


@dataclass(frozen=True)
class Ref:
    where: str  # path | query | body
    field: str
    type: str
    value: str

    @property
    def spot(self) -> str:
        return f"{self.where}.{self.field}"

    @property
    def shown(self) -> str:
        """Safe to store and display: ID numbers of real people keep only their last two characters."""
        return "…" + self.value[-2:] if self.type in PERSONAL else self.value


def _scalar(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return text if 0 < len(text) <= 200 else None


def _field_ref(where: str, field: str, value, api: ApiMap, segments: list[str]) -> Ref | None:
    text = _scalar(value)
    if text is None:
        return None
    name = snake(field)
    if name in STRONG and STRONG[name] not in {"email", "phone"}:
        return Ref(where, name, STRONG[name], text)  # a PAN in a request body is an object ID
    if name == "id" or name.endswith("_id"):
        return Ref(where, name, ref_type(name, segments), text)
    if name in api.param_types and where == "query":
        return Ref(where, name, api.param_types[name], text)
    return None


def in_request(api: ApiMap, endpoint: Endpoint, params: dict, query, body) -> list[Ref]:
    refs = []
    segments = list(endpoint.segments)
    for name, value in params.items():
        at = segments.index("{" + name + "}")
        refs.append(Ref("path", snake(name), ref_type(name, segments[:at]), value))
    for name, value in query:
        ref = _field_ref("query", name, value, api, segments)
        if ref:
            refs.append(ref)
    if isinstance(body, dict):
        for name, value in body.items():
            ref = _field_ref("body", name, value, api, segments)
            if ref:
                refs.append(ref)
    return refs


def issued_by(api: ApiMap, endpoint: Endpoint, node) -> list[tuple[dict, list[tuple[str, str]]]]:
    """Each object in a reply with the IDs it carries: [(object, [(type, id), ...]), ...]."""
    out: list[tuple[dict, list[tuple[str, str]]]] = []
    total = 0

    def visit(item, name: str) -> None:
        nonlocal total
        if total >= MAX_ISSUED:
            return
        if isinstance(item, list):
            for child in item:
                visit(child, name)
            return
        if not isinstance(item, dict):
            return
        ids = []
        for key, value in item.items():
            if isinstance(value, (dict, list)):
                generic = snake(key) in {"data", "items", "results", "rows", "content"}
                visit(value, name if generic else resource_of([key]))
                continue
            text = _scalar(value)
            if text is None:
                continue
            field = snake(key)
            if field == "id":
                ids.append((name, text))
            elif field.endswith("_id"):
                ids.append((field[:-3], text))
            elif field in api.param_types:
                ids.append((api.param_types[field], text))
            elif hard_to_guess(text):
                ids.append(("*", text))
        if ids:
            total += len(ids)
            out.append((item, ids))

    visit(node, endpoint.resource)
    return out

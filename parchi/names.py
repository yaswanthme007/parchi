"""Turning messy field and path names into comparable ones."""

from __future__ import annotations

import re
from functools import lru_cache

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_VERSION = re.compile(r"^v\d+$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_HEX = re.compile(r"^[0-9a-f]{12,}$", re.I)
# Words in a path that say what is done, not what it is done to.
_ACTIONS = {"search", "list", "all", "latest", "recent", "find", "query", "filter", "export", "me", "mine", "self"}
_PAN = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")


@lru_cache(maxsize=8192)
def snake(name: str) -> str:
    return _CAMEL.sub("_", name).replace("-", "_").replace(" ", "_").lower()


@lru_cache(maxsize=2048)
def singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def is_version(segment: str) -> bool:
    return bool(_VERSION.match(segment))


def looks_like_id(segment: str) -> bool:
    """Used only when no OpenAPI file describes the path."""
    if segment.isdigit() or _UUID.match(segment) or _HEX.match(segment) or _PAN.match(segment):
        return True
    return len(segment) >= 6 and any(c.isdigit() for c in segment) and any(c.isalpha() for c in segment)


def hard_to_guess(value: str) -> bool:
    """A value nobody types by accident, so it can be matched without its type."""
    return bool(_UUID.match(value)) or (
        len(value) >= 16 and any(c.isdigit() for c in value) and any(c.isalpha() for c in value)
    )


def resource_of(segments: list[str]) -> str:
    """The nearest real noun in a path, ignoring version markers and parameters."""
    for segment in reversed(segments):
        if segment and not segment.startswith("{") and not is_version(segment) and segment.lower() not in _ACTIONS:
            return singular(snake(segment))
    return "object"


def ref_type(field: str, segments: list[str]) -> str:
    """The kind of object a parameter points at: record_id is a record."""
    field = snake(field)
    if field == "id":
        return resource_of(segments)
    if field.endswith("_id"):
        return field[:-3]
    return resource_of(segments) if segments else field

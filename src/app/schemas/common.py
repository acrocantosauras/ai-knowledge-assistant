"""Shared checks for request bodies."""

import json
import math
import re
from typing import Any

from pydantic import BaseModel, model_validator

MAX_NESTING = 20
MAX_JSON_FIELD_BYTES = 10_000  # one metadata / preferences value per request
MAX_STORED_JSON_BYTES = 20_000  # after merging with what is already saved

# NUL cannot be stored in PostgreSQL; a lone surrogate cannot be encoded.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


def json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _check_values(data: Any) -> None:
    pending = [(data, 0)]  # iterative, so deep input cannot overflow the stack
    while pending:
        value, depth = pending.pop()
        if depth > MAX_NESTING:
            raise ValueError("Data is nested too deeply")
        if isinstance(value, str):
            if _UNSTORABLE.search(value):
                raise ValueError("Text contains characters that cannot be stored")
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("Numbers must be finite")
        elif isinstance(value, dict):
            pending.extend((item, depth + 1) for pair in value.items() for item in pair)
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)


class RequestModel(BaseModel):
    """Base class for request bodies: rejects data the database cannot hold."""

    @model_validator(mode="before")
    @classmethod
    def reject_unstorable_values(cls, data: Any) -> Any:
        _check_values(data)
        return data


def small_json(value: Any) -> Any:
    """Field validator body for free-form JSON objects."""
    if value is not None and json_size(value) > MAX_JSON_FIELD_BYTES:
        raise ValueError(f"Must be at most {MAX_JSON_FIELD_BYTES:,} bytes of JSON")
    return value


def not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Must not be blank")
    return value

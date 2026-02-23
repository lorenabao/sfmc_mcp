from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4


@dataclass(frozen=True)
class ToolError:
    code: str
    message: str
    details: dict[str, Any] | None = None


def ok(tool: str, data: Any, *, warnings: list[str] | None = None, meta: dict[str, Any] | None = None) -> dict:
    return {
        "ok": True,
        "tool": tool,
        "meta": {
            "request_id": str(uuid4()),
            "warnings": warnings or [],
            **(meta or {}),
        },
        "data": data,
    }


def fail(tool: str, error: ToolError, *, warnings: list[str] | None = None, meta: dict[str, Any] | None = None) -> dict:
    return {
        "ok": False,
        "tool": tool,
        "meta": {
            "request_id": str(uuid4()),
            "warnings": warnings or [],
            **(meta or {}),
        },
        "error": {
            "code": error.code,
            "message": error.message,
            "details": error.details,
        },
    }

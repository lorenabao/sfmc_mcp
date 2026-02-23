from __future__ import annotations

"""Normalize FastMCP results so downstream code deals with plain JSON.

FastMCP may return rich content objects (TextContent / JsonContent) which are
Pydantic models. If these objects are ever JSON-encoded with `default=str` (or
otherwise coerced), they become repr() strings like:

    "type='text' text='{...}' annotations=None _meta=None"

That makes it hard to reliably parse tool results.

We normalize any Pydantic-like objects into dicts via `.model_dump()` and recurse
through lists/dicts, producing JSON-serializable structures.
"""

from typing import Any


def _model_dump_if_possible(obj: Any) -> Any:
    md = getattr(obj, "model_dump", None)
    if callable(md):
        try:
            return md()
        except Exception:
            return obj
    return obj


def normalize_mcp_result(value: Any) -> Any:
    """Return a JSON-serializable representation of a FastMCP result."""

    # primitives
    if value is None or isinstance(value, (str, int, float, bool)):
        return value

    # dict
    if isinstance(value, dict):
        return {k: normalize_mcp_result(v) for k, v in value.items()}

    # list/tuple
    if isinstance(value, (list, tuple)):
        return [normalize_mcp_result(v) for v in value]

    # pydantic models or other objects
    dumped = _model_dump_if_possible(value)
    if dumped is value:
        # last resort: return string (but avoid this if possible)
        return str(value)

    return normalize_mcp_result(dumped)

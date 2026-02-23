from __future__ import annotations

from ..config import get_settings


def _get_attr_any(obj, names: list[str], default):
    for n in names:
        if hasattr(obj, n):
            return getattr(obj, n)
    return default


def clamp_limit(limit: int | None) -> int:
    s = get_settings()

    # Support both styles: MAX_LIST_LIMIT / max_list_limit
    max_limit = _get_attr_any(s, ["MAX_LIST_LIMIT", "max_list_limit"], 200)
    default_limit = _get_attr_any(s, ["DEFAULT_LIST_LIMIT", "default_list_limit"], 20)

    if limit is None:
        return default_limit

    try:
        n = int(limit)
    except Exception:
        return default_limit

    if n < 1:
        n = 1
    if n > max_limit:
        n = max_limit
    return n

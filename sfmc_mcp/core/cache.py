from __future__ import annotations

import time
from dataclasses import dataclass
from threading import RLock
from typing import Any, Callable


@dataclass
class CacheItem:
    value: Any
    expires_at: float


class TTLCache:
    """
    Simple in-process TTL cache.
    Good for local studio + single-process MCP server.
    """
    def __init__(self):
        self._lock = RLock()
        self._data: dict[str, CacheItem] = {}

    def get(self, key: str) -> Any | None:
        now = time.time()
        with self._lock:
            item = self._data.get(key)
            if not item:
                return None
            if item.expires_at < now:
                self._data.pop(key, None)
                return None
            return item.value

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        with self._lock:
            self._data[key] = CacheItem(value=value, expires_at=time.time() + ttl_seconds)

    def get_or_set(self, key: str, ttl_seconds: int, fn: Callable[[], Any]) -> Any:
        v = self.get(key)
        if v is not None:
            return v
        v = fn()
        self.set(key, v, ttl_seconds)
        return v

    def clear_prefix(self, prefix: str) -> int:
        with self._lock:
            keys = [k for k in self._data.keys() if k.startswith(prefix)]
            for k in keys:
                self._data.pop(k, None)
            return len(keys)


GLOBAL_CACHE = TTLCache()

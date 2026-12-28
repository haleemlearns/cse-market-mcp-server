"""Tiny thread-safe TTL cache (stdlib only).

Used to avoid hammering cse.lk / TradingView scanner with duplicate
requests (e.g. get_top_gainers/losers/volume all read detail trades,
get_chart_data needs stockId lookup before the real call, etc.).
"""

import threading
import time


class TTLCache:
    def __init__(self, default_ttl: float = 60.0):
        self._store = {}
        self._lock = threading.Lock()
        self.default_ttl = default_ttl

    def get(self, key):
        now = time.time()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            value, expires_at = item
            if now > expires_at:
                del self._store[key]
                return None
            return value

    def set(self, key, value, ttl: float = None):
        expire = time.time() + (self.default_ttl if ttl is None else ttl)
        with self._lock:
            self._store[key] = (value, expire)

    def clear(self):
        with self._lock:
            self._store.clear()

"""Tiny cache: Redis when AETHER_REDIS_URL is set (and reachable), otherwise in-process TTL dict. A version counter invalidates all keys."""
from __future__ import annotations
import json, time, threading
from .config import get_settings


class Cache:
    def __init__(self):
        self._mem: dict[str, tuple[float, str]] = {}; self._lock = threading.Lock(); self._ver = 0; self._r = None
        url = get_settings().redis_url
        if url:
            try:
                import redis; self._r = redis.Redis.from_url(url, socket_timeout=1); self._r.ping()
            except Exception: self._r = None
    @property
    def backend(self) -> str: return "redis" if self._r else "memory"
    def _ver_get(self) -> int:
        if self._r:
            try: return int(self._r.get("aether:ver") or 0)
            except Exception: return self._ver
        return self._ver
    def bump(self):
        self._ver += 1
        if self._r:
            try: self._r.incr("aether:ver")
            except Exception: pass
    def get_or_set(self, key: str, fn, ttl: int = 30):
        k = f"aether:{self._ver_get()}:{key}"
        if self._r:
            try:
                v = self._r.get(k)
                if v: return json.loads(v)
                out = fn(); self._r.setex(k, ttl, json.dumps(out, default=str)); return out
            except Exception: pass
        with self._lock:
            hit = self._mem.get(k)
            if hit and hit[0] > time.time(): return json.loads(hit[1])
        out = fn()
        with self._lock: self._mem[k] = (time.time() + ttl, json.dumps(out, default=str))
        return out

cache = Cache()

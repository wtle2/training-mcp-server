"""SQLite cache with expiry, plus a ledger that keeps Strava requests under its rate limits."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

MINUTE = 60
HOUR = 3600
DAY = 86400


class RateLimitExceeded(Exception):
    """Raised before a request is sent when the local budget is used up."""


class Cache:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT NOT NULL,"
            " expires_at REAL NOT NULL)")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS requests (ts REAL NOT NULL, api TEXT NOT NULL)")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self._conn.commit()

    def get(self, key: str) -> Any | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value, expires_at FROM cache WHERE key = ?", (key,)).fetchone()
        if not row or row[1] < time.time():
            return None
        return json.loads(row[0])

    def set(self, key: str, value: Any, ttl: float) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO cache (key, value, expires_at) VALUES (?, ?, ?)",
                (key, json.dumps(value), time.time() + ttl))
            self._conn.commit()

    def get_or_fetch(self, key: str, ttl: float, fetch: Callable[[], Any]) -> Any:
        hit = self.get(key)
        if hit is not None:
            return hit
        value = fetch()
        if value is not None:
            self.set(key, value, ttl)
        return value

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM cache")
            self._conn.commit()

    # small key/value store used by the rate ledger
    def kv_get(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def kv_set(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, value))
            self._conn.commit()


class RateLedger:
    """Counts requests in SQLite and also trusts Strava's own usage headers.

    Strava's limits: 100 read requests per 15 minutes (resets at :00, :15, :30, :45 UTC)
    and 1,000 per day (resets at midnight UTC). We stop a little short of both."""

    def __init__(self, cache: Cache, api: str = "strava", per_15min: int = 95, per_day: int = 950,
                 clock: Callable[[], float] = time.time):
        self.cache, self.api = cache, api
        self.per_15min, self.per_day = per_15min, per_day
        self.clock = clock

    def _windows(self) -> tuple[float, float]:
        now = self.clock()
        quarter = now - (now % (15 * MINUTE))
        day = datetime.fromtimestamp(now, timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0).timestamp()
        return quarter, day

    def usage(self) -> tuple[int, int]:
        quarter, day = self._windows()
        with self.cache._lock:
            q = self.cache._conn.execute(
                "SELECT COUNT(*) FROM requests WHERE api = ? AND ts >= ?", (self.api, quarter)).fetchone()[0]
            d = self.cache._conn.execute(
                "SELECT COUNT(*) FROM requests WHERE api = ? AND ts >= ?", (self.api, day)).fetchone()[0]
        # Strava's header numbers win when they are higher (e.g. other apps sharing the quota)
        hdr = self.cache.kv_get(f"{self.api}:header_usage")
        if hdr:
            ts, hq, hd = json.loads(hdr)
            if ts >= quarter:
                q = max(q, hq)
            if ts >= day:
                d = max(d, hd)
        return q, d

    def check(self) -> None:
        q, d = self.usage()
        if q >= self.per_15min:
            wait = int(15 * MINUTE - (self.clock() % (15 * MINUTE)))
            raise RateLimitExceeded(
                f"Strava 15-minute budget used ({q}/{self.per_15min}). Try again in about {wait // 60 + 1} min.")
        if d >= self.per_day:
            raise RateLimitExceeded(
                f"Strava daily budget used ({d}/{self.per_day}). It resets at midnight UTC (6 pm Central).")

    def record(self, headers: dict | None = None) -> None:
        now = self.clock()
        with self.cache._lock:
            self.cache._conn.execute("INSERT INTO requests (ts, api) VALUES (?, ?)", (now, self.api))
            self.cache._conn.execute("DELETE FROM requests WHERE ts < ?", (now - 2 * DAY,))
            self.cache._conn.commit()
        usage = None
        if headers:
            usage = headers.get("x-readratelimit-usage") or headers.get("x-ratelimit-usage")
        if usage:
            try:
                hq, hd = (int(x) for x in usage.split(",")[:2])
                self.cache.kv_set(f"{self.api}:header_usage", json.dumps([now, hq, hd]))
            except ValueError:
                pass

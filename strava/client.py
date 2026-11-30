"""Small Strava API v3 client: caching, rate-limit budget, retries with backoff."""

from __future__ import annotations

import random
import time
from datetime import date

import httpx

from cache import Cache, RateLedger, RateLimitExceeded
from cache.store import DAY, MINUTE
from common import timeutil
from strava.auth import REAUTH_HINT, StravaAuthError, TokenStore

API = "https://www.strava.com/api/v3"


class StravaError(Exception):
    """Any Strava failure other than auth (network, 5xx, rate limit)."""


class StravaRateLimited(StravaError):
    pass


class StravaClient:
    def __init__(self, cache: Cache, tokens: TokenStore | None = None, http: httpx.Client | None = None,
                 retries: int = 3, sleep=time.sleep):
        self.cache = cache
        self.http = http or httpx.Client(timeout=30)
        self.tokens = tokens or TokenStore(http=self.http)
        self.ledger = RateLedger(cache, "strava")
        self.retries, self.sleep = retries, sleep

    # -- low level -----------------------------------------------------------------
    def _get(self, path: str, params: dict | None = None):
        try:
            self.ledger.check()
        except RateLimitExceeded as exc:
            raise StravaRateLimited(str(exc)) from exc
        refreshed = False
        for attempt in range(self.retries + 1):
            token = self.tokens.access_token()
            try:
                resp = self.http.get(f"{API}{path}", params=params,
                                     headers={"Authorization": f"Bearer {token}"})
            except httpx.HTTPError as exc:
                if attempt >= self.retries:
                    raise StravaError(f"Network error talking to Strava: {exc}") from exc
                self._backoff(attempt)
                continue
            self.ledger.record(resp.headers)
            if resp.status_code == 401 and not refreshed:
                self.tokens.refresh()
                refreshed = True
                continue
            if resp.status_code in (401, 403):
                raise StravaAuthError(f"Strava refused access (HTTP {resp.status_code}). {REAUTH_HINT}")
            if resp.status_code == 429:
                raise StravaRateLimited("Strava says the rate limit is reached; wait 15 minutes.")
            if resp.status_code == 404:
                raise StravaError(f"Not found on Strava: {path}")
            if resp.status_code >= 500:
                if attempt >= self.retries:
                    raise StravaError(f"Strava server error HTTP {resp.status_code}")
                self._backoff(attempt)
                continue
            resp.raise_for_status()
            return resp.json()
        raise StravaError("Strava request failed after retries")

    def _backoff(self, attempt: int) -> None:
        self.sleep(min(2 ** attempt + random.random(), 20))

    # -- endpoints ------------------------------------------------------------------
    def list_activities(self, start: date, end: date) -> list[dict]:
        key = f"strava:list:{start}:{end}"
        ttl = 30 * DAY if timeutil.is_settled(end) else 15 * MINUTE

        def fetch():
            after, before = timeutil.range_epochs(start, end)
            out, page = [], 1
            while True:
                batch = self._get("/athlete/activities",
                                  {"after": after, "before": before, "page": page, "per_page": 200})
                out.extend(batch)
                if len(batch) < 200:
                    return out
                page += 1
        return self.cache.get_or_fetch(key, ttl, fetch)

    def get_activity(self, activity_id: int | str) -> dict:
        key = f"strava:activity:{activity_id}"
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        act = self._get(f"/activities/{activity_id}")
        start = timeutil.to_local(act.get("start_date"))
        settled = start is not None and timeutil.is_settled(start.date())
        self.cache.set(key, act, 30 * DAY if settled else 15 * MINUTE)
        return act

    def get_streams(self, activity_id: int | str,
                    keys: tuple[str, ...] = ("time", "heartrate", "velocity_smooth", "watts")) -> dict:
        """Returns {"time": [...], "heartrate": [...], ...}; missing streams are left out."""
        key = f"strava:streams:{activity_id}:{','.join(keys)}"

        def fetch():
            try:
                raw = self._get(f"/activities/{activity_id}/streams",
                                {"keys": ",".join(keys), "key_by_type": "true"})
            except StravaError as exc:
                if "Not found" in str(exc):
                    return {}
                raise
            if isinstance(raw, list):  # older response shape
                return {s["type"]: s.get("data", []) for s in raw}
            return {k: v.get("data", []) for k, v in raw.items()}
        return self.cache.get_or_fetch(key, 30 * DAY, fetch)

    def get_athlete_zones(self) -> list[dict] | None:
        def fetch():
            data = self._get("/athlete/zones")
            return (data.get("heart_rate") or {}).get("zones")
        try:
            return self.cache.get_or_fetch("strava:athlete_zones", 7 * DAY, fetch)
        except (StravaError, StravaAuthError):
            return None

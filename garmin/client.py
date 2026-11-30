"""Garmin Connect (unofficial) via python-garminconnect, reusing saved session tokens only.

The server never logs in with a password. If the tokens are missing, expired past refresh,
or Garmin blocks the request, calls raise GarminAuthError / GarminError with a clear message."""

from __future__ import annotations

import os
import threading
from datetime import date
from typing import Any, Callable

from cache import Cache
from cache.store import DAY, MINUTE
from common import config, timeutil

REAUTH_HINT = "Run `uv run auth_garmin.py` in the project folder to log in to Garmin again."


class GarminError(Exception):
    pass


class GarminAuthError(GarminError):
    pass


def _token_file() -> str:
    return os.path.join(config.GARMIN_TOKEN_DIR, "garmin_tokens.json")


class GarminSource:
    def __init__(self, cache: Cache, api: Any | None = None, factory: Callable[[], Any] | None = None):
        self.cache = cache
        self._api = api
        self._factory = factory or self._login_from_tokens
        self._lock = threading.Lock()

    # -- session ---------------------------------------------------------------------
    @staticmethod
    def _login_from_tokens():
        from garminconnect import Garmin, GarminConnectAuthenticationError

        if not os.path.exists(_token_file()):
            raise GarminAuthError(f"No Garmin session tokens in {config.GARMIN_TOKEN_DIR}. {REAUTH_HINT}")
        g = Garmin()  # no email/password: tokens only
        try:
            g.login(config.GARMIN_TOKEN_DIR)
        except GarminConnectAuthenticationError as exc:
            raise GarminAuthError(f"Garmin session expired or was rejected ({exc}). {REAUTH_HINT}") from exc
        except Exception as exc:  # network, Cloudflare block, 429 on login
            raise GarminError(f"Could not start a Garmin session: {exc}. "
                              f"If this keeps happening: {REAUTH_HINT}") from exc
        return g

    def api(self):
        with self._lock:
            if self._api is None:
                self._api = self._factory()
            return self._api

    def _call(self, method: str, *args):
        from garminconnect import (GarminConnectAuthenticationError, GarminConnectConnectionError,
                                   GarminConnectNotFoundError, GarminConnectTooManyRequestsError)
        api = self.api()
        try:
            return getattr(api, method)(*args)
        except GarminConnectNotFoundError:
            return None
        except GarminConnectAuthenticationError as exc:
            self._api = None
            raise GarminAuthError(f"Garmin session is no longer valid ({exc}). {REAUTH_HINT}") from exc
        except GarminConnectTooManyRequestsError as exc:
            raise GarminError("Garmin is rate-limiting or blocking requests (HTTP 429). Wait an hour; "
                              f"if it persists, {REAUTH_HINT}") from exc
        except GarminConnectConnectionError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (401, 403):
                self._api = None
                raise GarminAuthError(f"Garmin refused access (HTTP {status}). {REAUTH_HINT}") from exc
            raise GarminError(f"Garmin request failed: {exc}") from exc

    def _cached(self, key: str, d: date | None, method: str, *args, short: float = 30 * MINUTE,
                long: float = 7 * DAY):
        ttl = long if d is not None and timeutil.is_settled(d) else short
        hit = self.cache.get(key)
        if hit is not None:
            return hit.get("v")
        value = self._call(method, *args)
        self.cache.set(key, {"v": value}, ttl)  # cache "no data" answers too
        return value

    # -- daily health ------------------------------------------------------------------
    def sleep(self, d: date):
        return self._cached(f"garmin:sleep:{d}", d, "get_sleep_data", d.isoformat())

    def hrv(self, d: date):
        return self._cached(f"garmin:hrv:{d}", d, "get_hrv_data", d.isoformat())

    def heart_rates(self, d: date):
        return self._cached(f"garmin:hr:{d}", d, "get_heart_rates", d.isoformat())

    def stress(self, d: date):
        return self._cached(f"garmin:stress:{d}", d, "get_stress_data", d.isoformat())

    def body_battery(self, start: date, end: date):
        return self._cached(f"garmin:bb:{start}:{end}", end, "get_body_battery",
                            start.isoformat(), end.isoformat())

    def user_summary(self, d: date):
        return self._cached(f"garmin:summary:{d}", d, "get_user_summary", d.isoformat())

    def training_status(self, d: date):
        return self._cached(f"garmin:tstatus:{d}", d, "get_training_status", d.isoformat())

    def training_readiness(self, d: date):
        return self._cached(f"garmin:readiness:{d}", d, "get_training_readiness", d.isoformat())

    def max_metrics(self, d: date):
        return self._cached(f"garmin:maxmetrics:{d}", d, "get_max_metrics", d.isoformat())

    # -- activities ----------------------------------------------------------------------
    def activities(self, start: date, end: date) -> list[dict]:
        return self._cached(f"garmin:acts:{start}:{end}", end, "get_activities_by_date",
                            start.isoformat(), end.isoformat(), short=15 * MINUTE, long=30 * DAY) or []

    def activity(self, activity_id: str):
        return self._cached(f"garmin:act:{activity_id}", None, "get_activity", activity_id,
                            short=6 * 3600)

    def splits(self, activity_id: str):
        return self._cached(f"garmin:splits:{activity_id}", None, "get_activity_splits", activity_id,
                            short=6 * 3600)

    def streams(self, activity_id: str) -> dict:
        """Per-sample data shaped like Strava streams: time (s from start), heartrate,
        velocity_smooth (m/s), watts. Garmin downsamples to ~2,000 points."""
        key = f"garmin:streams:{activity_id}"
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        from garminconnect import parse_activity_detail_metrics
        raw = self._call("get_activity_details", activity_id)
        samples = parse_activity_detail_metrics(raw) if raw else []
        out: dict = {}
        if samples:
            t0 = None
            times = []
            for i, s in enumerate(samples):
                ts = s.get("directTimestamp")
                if ts is not None:
                    t0 = ts if t0 is None else t0
                    times.append((ts - t0) / 1000)
                else:
                    times.append(s.get("sumElapsedDuration") or s.get("sumDuration") or float(i))
            out["time"] = times
            for src, dst in (("directHeartRate", "heartrate"), ("directSpeed", "velocity_smooth"),
                             ("directPower", "watts")):
                vals = [s.get(src) for s in samples]
                if any(v is not None for v in vals):
                    out[dst] = vals
        self.cache.set(key, out, 30 * DAY)
        return out

    def hr_in_zones(self, activity_id: str):
        return self._cached(f"garmin:hrz:{activity_id}", None, "get_activity_hr_in_timezones", activity_id,
                            short=6 * 3600)

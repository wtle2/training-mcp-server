import json
import time
from datetime import date

import httpx
import pytest
import respx

from strava import StravaAuthError
from strava import normalize
from strava.client import API, StravaRateLimited
from tests.conftest import RUN, SWIM


@respx.mock
def test_refreshes_expired_token(strava, token_file):
    token_file.write_text(json.dumps({"access_token": "old", "refresh_token": "R", "expires_at": 0}))
    refresh = respx.post("https://www.strava.com/oauth/token").mock(return_value=httpx.Response(
        200, json={"access_token": "NEW", "refresh_token": "R2", "expires_at": time.time() + 21600}))
    route = respx.get(f"{API}/activities/111").mock(return_value=httpx.Response(200, json=RUN))
    strava.get_activity(111)
    assert refresh.called
    assert route.calls.last.request.headers["Authorization"] == "Bearer NEW"
    assert json.loads(token_file.read_text())["refresh_token"] == "R2"


@respx.mock
def test_revoked_refresh_token_says_rerun_auth(strava, token_file):
    token_file.write_text(json.dumps({"access_token": "old", "refresh_token": "bad", "expires_at": 0}))
    respx.post("https://www.strava.com/oauth/token").mock(return_value=httpx.Response(400))
    with pytest.raises(StravaAuthError, match="auth_strava.py"):
        strava.get_activity(111)


def test_missing_token_file(tmp_path):
    from strava.auth import TokenStore
    with pytest.raises(StravaAuthError, match="auth_strava.py"):
        TokenStore(tmp_path / "nope.json").access_token()


@respx.mock
def test_429_raises_rate_limited(strava):
    respx.get(f"{API}/activities/111").mock(return_value=httpx.Response(429))
    with pytest.raises(StravaRateLimited):
        strava.get_activity(111)


@respx.mock
def test_local_budget_blocks_before_sending(strava):
    route = respx.get(f"{API}/activities/111").mock(return_value=httpx.Response(200, json=RUN))
    strava.ledger.record({"x-readratelimit-usage": "99,10"})
    with pytest.raises(StravaRateLimited, match="15-minute"):
        strava.get_activity(111)
    assert not route.called


@respx.mock
def test_retries_5xx_then_succeeds(strava):
    respx.get(f"{API}/activities/111").mock(
        side_effect=[httpx.Response(502), httpx.Response(200, json=RUN)])
    assert strava.get_activity(111)["id"] == 111


@respx.mock
def test_list_is_cached(strava):
    route = respx.get(f"{API}/athlete/activities").mock(return_value=httpx.Response(200, json=[RUN]))
    strava.list_activities(date(2026, 11, 23), date(2026, 11, 29))
    strava.list_activities(date(2026, 11, 23), date(2026, 11, 29))
    assert route.call_count == 1


def test_run_summary_units():
    s = normalize.summary(RUN)
    assert s["date"] == "2026-11-24" and s["start"] == "06:00"   # 12:00Z = 6:00 CST
    assert s["distance_mi"] == 5.0
    assert s["pace_per_mi"] == "10:00"
    assert s["avg_hr"] == 148 and s["avg_power"] is None
    assert s["duration"] == "0:50:00"


def test_swim_without_hr():
    s = normalize.summary(SWIM)
    assert s["distance_yd"] == 3000
    assert s["pace_per_100yd"] == "1:30"
    assert s["avg_hr"] is None and s["max_hr"] is None
    d = normalize.detail(SWIM, {}, None)
    assert d["hr_zones"] is None and d["laps"] == []

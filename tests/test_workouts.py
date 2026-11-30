import json
from datetime import date

import httpx
import pytest
import respx

from cache import Cache
from common import zones
from garmin import GarminSource
from strava.client import API
from tests.conftest import RIDE, RUN, SWIM, hr_streams
from workouts import BothSourcesFailed, Workouts, parse_target


class FakeGarmin:
    def get_activities_by_date(self, s, e, *a):
        return [{"activityId": 77, "activityName": "Garmin run", "startTimeLocal": "2026-11-24 06:00:00",
                 "activityType": {"typeKey": "running"}, "duration": 1800, "movingDuration": 1800,
                 "distance": 4828.032, "averageHR": 140, "averageSpeed": 2.68224}]

    def get_activity_hr_in_timezones(self, aid):
        return [{"zoneNumber": 1, "secsInZone": 600}, {"zoneNumber": 2, "secsInZone": 1200}]


@pytest.fixture
def w(strava):
    return Workouts(strava, GarminSource(Cache(":memory:"), api=FakeGarmin()))


@respx.mock
def test_list_activities_strava_with_sport_filter(w):
    respx.get(f"{API}/athlete/activities").mock(return_value=httpx.Response(200, json=[RIDE, RUN, SWIM]))
    out = w.list_activities("2026-11-23", "2026-11-29", sport="run")
    assert out["source"] == "strava" and out["count"] == 1
    a = out["activities"][0]
    assert a["name"] == "Easy run" and "_sport" not in a


@respx.mock
def test_weekly_summary(w):
    zones.save_zones({"threshold_hr": 160})
    respx.get(f"{API}/athlete/activities").mock(return_value=httpx.Response(200, json=[RUN, SWIM, RIDE]))
    respx.get(f"{API}/activities/111/streams").mock(return_value=httpx.Response(200, json=hr_streams(601, 140)))
    respx.get(f"{API}/activities/333/streams").mock(return_value=httpx.Response(200, json=hr_streams(301, 150)))
    out = w.weekly_summary("2026-11-23")
    assert out["week"] == ["2026-11-23", "2026-11-29"]
    assert out["by_sport"]["run"] == {"sessions": 1, "hours": 0.83, "distance_mi": 5.0}
    assert out["by_sport"]["swim"]["distance_yd"] == 3000
    assert out["by_sport"]["bike"]["distance_mi"] == 20.0
    assert out["total_hours"] == 2.58 and out["sessions_without_hr"] == 1   # the swim
    z = {r["zone"]: r["hours"] for r in out["hr_zones"]["zones"]}
    assert z[2] == round(600 / 3600, 2) and z[3] == round(300 / 3600, 2)


@respx.mock
def test_falls_back_to_garmin_when_strava_auth_fails(w, token_file):
    token_file.unlink()
    out = w.list_activities("2026-11-24")
    assert out["source"] == "garmin" and "auth_strava.py" in out["strava_error"]
    assert out["activities"][0]["id"] == "garmin:77"
    assert out["activities"][0]["pace_per_mi"] == "10:00"


def test_both_sources_failing(strava, token_file, tmp_path, monkeypatch):
    from common import config
    monkeypatch.setattr(config, "GARMIN_TOKEN_DIR", str(tmp_path / "none"))
    token_file.unlink()
    w = Workouts(strava, GarminSource(Cache(":memory:")))
    with pytest.raises(BothSourcesFailed) as exc:
        w.list_activities("2026-11-24")
    assert "auth_strava.py" in str(exc.value) and "auth_garmin.py" in str(exc.value)


@respx.mock
def test_get_activity_detail(w):
    respx.get(f"{API}/activities/111").mock(return_value=httpx.Response(200, json=RUN))
    respx.get(f"{API}/activities/111/streams").mock(return_value=httpx.Response(200, json=hr_streams(601, 140)))
    zones.save_zones({"max_hr": 190})
    d = w.get_activity("111")
    assert d["laps"][0]["pace_per_mi"] == "10:00" and d["mile_splits"][0]["avg_hr"] == 145
    assert d["hr_zones"]["zones"][2]["minutes"] == 10.0   # 140 bpm = zone 3 of max 190
    assert "_seconds" not in d["hr_zones"]


@respx.mock
def test_compare_easy_run_hr_under_155(w):
    respx.get(f"{API}/activities/111").mock(return_value=httpx.Response(200, json=RUN))
    hrs = [150] * 450 + [160] * 151       # 75% under 155
    respx.get(f"{API}/activities/111/streams").mock(return_value=httpx.Response(
        200, json={"time": {"data": list(range(601))}, "heartrate": {"data": hrs}}))
    r = w.compare_to_target("111", "easy run, HR under 155")
    assert r["metric"] == "hr" and r["range"]["high"] == 155
    assert r["pct_in_range"] == 75.0 and r["pct_above"] == 25.0
    assert r["average"] == 152 and r["average_met"] is True


@respx.mock
def test_compare_swim_without_hr(w):
    respx.get(f"{API}/activities/222").mock(return_value=httpx.Response(200, json=SWIM))
    respx.get(f"{API}/activities/222/streams").mock(return_value=httpx.Response(200, json={}))
    r = w.compare_to_target("222", "HR under 140")
    assert r["average"] is None and "No hr data" in r["verdict"]


def test_parse_targets():
    assert parse_target("HR 140-150", lambda: None) == {"metric": "hr", "low": 140, "high": 150}
    assert parse_target("tempo pace 7:30 to 7:45", lambda: None) == {"metric": "pace", "low": 450, "high": 465}
    assert parse_target("bike power over 200w", lambda: None) == {"metric": "power", "low": 200, "high": None}
    assert parse_target("run w/ strides, pace under 9:00", lambda: None)["metric"] == "pace"
    z = parse_target("zone 2", lambda: zones.hr_zones({"threshold_hr": 160}))
    assert (z["low"], z["high"]) == (136, 143)
    with pytest.raises(ValueError):
        parse_target("go hard", lambda: None)

import httpx
import pytest
import respx

from cache import Cache
from common import zones
from garmin import GarminSource
from strava.client import API
from tests.conftest import RIDE, RUN, SWIM, hr_streams
from workouts import BothSourcesFailed, Workouts, parse_target

G_RUN = {"activityId": 77, "activityName": "Garmin run", "startTimeLocal": "2026-11-24 06:00:00",
         "activityType": {"typeKey": "running"}, "duration": 1800, "movingDuration": 1800,
         "distance": 4828.032, "averageHR": 140, "maxHR": 158, "averageSpeed": 2.68224}
G_SWIM = {"activityId": 78, "activityName": "Pool swim", "startTimeLocal": "2026-11-25 05:30:00",
          "activityType": {"typeKey": "lap_swimming"}, "duration": 2700, "movingDuration": 2700,
          "distance": 2743.2, "averageSpeed": 1.016}
G_RIDE = {"activityId": 79, "activityName": "Trainer ride", "startTimeLocal": "2026-11-26 17:00:00",
          "activityType": {"typeKey": "indoor_cycling"}, "duration": 3600, "movingDuration": 3600,
          "distance": 32186.88, "averageHR": 135, "averageSpeed": 8.9408, "avgPower": 180}


class FakeGarmin:
    def __init__(self):
        self.calls = []

    def get_activities_by_date(self, s, e, *a):
        self.calls.append("list")
        return [G_RUN, G_SWIM, G_RIDE]

    def get_activity_hr_in_timezones(self, aid):
        return {"77": [{"zoneNumber": 1, "secsInZone": 600}, {"zoneNumber": 2, "secsInZone": 1200}],
                "79": [{"zoneNumber": 1, "secsInZone": 1600}, {"zoneNumber": 2, "secsInZone": 2000}]}.get(str(aid), [])

    def get_activity(self, aid):
        return {**G_RUN, "activityId": int(aid)} if str(aid) == "77" else None

    def get_activity_splits(self, aid):
        return {"lapDTOs": [{"lapIndex": 1, "distance": 1609.344, "duration": 600, "averageSpeed": 2.68224,
                             "averageHR": 138}]}

    def get_activity_details(self, aid):
        # 601 samples, 1 s apart: 450 at 150 bpm then 151 at 160 bpm (75% under 155)
        hrs = [150] * 450 + [160] * 151
        return {"metricDescriptors": [{"key": "directTimestamp", "metricsIndex": 0},
                                      {"key": "directHeartRate", "metricsIndex": 1}],
                "activityDetailMetrics": [{"metrics": [1_000_000 + i * 1000, h]} for i, h in enumerate(hrs)]}


class DeadGarmin(FakeGarmin):
    def get_activities_by_date(self, s, e, *a):
        from garminconnect import GarminConnectAuthenticationError
        raise GarminConnectAuthenticationError("401")


@pytest.fixture
def w(strava):
    return Workouts(strava, GarminSource(Cache(":memory:"), api=FakeGarmin()))


@pytest.fixture
def w_strava_fallback(strava):
    return Workouts(strava, GarminSource(Cache(":memory:"), api=DeadGarmin()))


@respx.mock
def test_list_activities_uses_garmin_first(w):
    strava_route = respx.get(f"{API}/athlete/activities").mock(return_value=httpx.Response(200, json=[RUN]))
    out = w.list_activities("2026-11-23", "2026-11-29", sport="run")
    assert out["source"] == "garmin" and out["count"] == 1 and not strava_route.called
    a = out["activities"][0]
    assert a["id"] == "garmin:77" and a["pace_per_mi"] == "10:00" and "_sport" not in a


@respx.mock
def test_falls_back_to_strava_when_garmin_fails(w_strava_fallback):
    respx.get(f"{API}/athlete/activities").mock(return_value=httpx.Response(200, json=[RIDE, RUN, SWIM]))
    out = w_strava_fallback.list_activities("2026-11-23", "2026-11-29", sport="run")
    assert out["source"] == "strava" and "auth_garmin.py" in out["garmin_error"]
    assert out["activities"][0]["name"] == "Easy run"


def test_both_sources_failing(strava, token_file):
    token_file.unlink()
    w = Workouts(strava, GarminSource(Cache(":memory:"), api=DeadGarmin()))
    with pytest.raises(BothSourcesFailed) as exc:
        w.list_activities("2026-11-24")
    assert "auth_strava.py" in str(exc.value) and "auth_garmin.py" in str(exc.value)


def test_weekly_summary_from_garmin(w):
    out = w.weekly_summary("2026-11-23")
    assert out["source"] == "garmin" and out["week"] == ["2026-11-23", "2026-11-29"]
    assert out["by_sport"]["run"] == {"sessions": 1, "hours": 0.5, "distance_mi": 3.0}
    assert out["by_sport"]["swim"]["distance_yd"] == 3000
    assert out["by_sport"]["bike"]["distance_mi"] == 20.0
    assert out["total_hours"] == 2.25 and out["sessions_without_hr"] == 1   # the swim
    z = {r["zone"]: r["hours"] for r in out["hr_zones"]["zones"]}
    assert z == {1: round(2200 / 3600, 2), 2: round(3200 / 3600, 2)}
    assert out["hr_zones"]["model"] == "Garmin watch zones"


@respx.mock
def test_weekly_summary_strava_fallback(w_strava_fallback):
    zones.save_zones({"threshold_hr": 160})
    respx.get(f"{API}/athlete/activities").mock(return_value=httpx.Response(200, json=[RUN, SWIM, RIDE]))
    respx.get(f"{API}/activities/111/streams").mock(return_value=httpx.Response(200, json=hr_streams(601, 140)))
    respx.get(f"{API}/activities/333/streams").mock(return_value=httpx.Response(200, json=hr_streams(301, 150)))
    out = w_strava_fallback.weekly_summary("2026-11-23")
    assert out["source"] == "strava" and out["total_hours"] == 2.58
    z = {r["zone"]: r["hours"] for r in out["hr_zones"]["zones"]}
    assert z[2] == round(600 / 3600, 2) and z[3] == round(300 / 3600, 2)


def test_get_garmin_activity_detail(w):
    d = w.get_activity("garmin:77")
    assert d["laps"][0]["pace_per_mi"] == "10:00" and d["laps"][0]["avg_hr"] == 138
    assert d["hr_zones"]["zones"][1]["minutes"] == 20.0 and "_seconds" not in d["hr_zones"]


@respx.mock
def test_get_strava_activity_detail(w):
    respx.get(f"{API}/activities/111").mock(return_value=httpx.Response(200, json=RUN))
    respx.get(f"{API}/activities/111/streams").mock(return_value=httpx.Response(200, json=hr_streams(601, 140)))
    zones.save_zones({"max_hr": 190})
    d = w.get_activity("111")
    assert d["mile_splits"][0]["avg_hr"] == 145
    assert d["hr_zones"]["zones"][2]["minutes"] == 10.0   # 140 bpm = zone 3 of max 190


def test_compare_garmin_run_hr_under_155(w):
    r = w.compare_to_target("garmin:77", "easy run, HR under 155")
    assert r["metric"] == "hr" and r["range"]["high"] == 155
    assert r["pct_in_range"] == 75.0 and r["pct_above"] == 25.0
    assert r["average"] == 152 and r["average_met"] is True


@respx.mock
def test_compare_strava_swim_without_hr(w):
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

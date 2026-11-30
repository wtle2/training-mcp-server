from datetime import timedelta

import pytest

from cache import Cache
from common import timeutil
from garmin import GarminAuthError, GarminSource
from recovery import Recovery

T = timeutil.today()


def sleep_raw(score, secs=27000):
    return {"dailySleepDTO": {"sleepTimeSeconds": secs, "deepSleepSeconds": 5400, "lightSleepSeconds": 14400,
                              "remSleepSeconds": 5400, "awakeSleepSeconds": 1800,
                              "sleepScores": {"overall": {"value": score, "qualifierKey": "GOOD"}}},
            "avgOvernightHrv": 52.0, "hrvStatus": "BALANCED", "restingHeartRate": 47}


class FakeGarmin:
    """Stands in for garminconnect.Garmin with canned responses keyed by date."""

    def __init__(self, today_sleep_score=60):
        self.calls = []
        self.today_sleep_score = today_sleep_score

    def get_sleep_data(self, d):
        self.calls.append(("sleep", d))
        if d == (T - timedelta(3)).isoformat():
            return {"dailySleepDTO": {"sleepTimeSeconds": None}}  # watch not worn
        return sleep_raw(self.today_sleep_score if d == T.isoformat() else 80)

    def get_hrv_data(self, d):
        return {"hrvSummary": {"lastNightAvg": 38, "weeklyAvg": 50, "lastNight5MinHigh": 70,
                               "baseline": {"balancedLow": 45, "balancedUpper": 58}, "status": "UNBALANCED"}}

    def get_heart_rates(self, d):
        return {"restingHeartRate": 48, "lastSevenDaysAvgRestingHeartRate": 47}

    def get_body_battery(self, s, e):
        days = timeutil.date_range(timeutil.parse_date(s), timeutil.parse_date(e))
        return [{"date": d.isoformat(), "charged": 60, "drained": 50,
                 "bodyBatteryValuesArray": [[0, 30], [1, 95 if d == T else 80], [2, 70]]} for d in days]

    def get_stress_data(self, d):
        return {"avgStressLevel": 28, "maxStressLevel": 90}

    def get_activities_by_date(self, s, e, *a):
        y = (T - timedelta(1)).isoformat()
        return [{"activityId": 9, "activityName": "Long ride", "startTimeLocal": f"{y} 07:00:00",
                 "activityType": {"typeKey": "road_biking"}, "duration": 10800, "distance": 90000,
                 "activityTrainingLoad": 300.0}]

    def get_training_status(self, d):
        return {"mostRecentTrainingStatus": {"latestTrainingStatusData": {"123": {
                    "primaryTrainingDevice": True, "trainingStatusFeedbackPhrase": "PRODUCTIVE_1",
                    "acuteTrainingLoadDTO": {"dailyTrainingLoadAcute": 650, "dailyTrainingLoadChronic": 560,
                                             "acwrStatus": "OPTIMAL"}}}},
                "mostRecentVO2Max": {"generic": {"vo2MaxPreciseValue": 52.4}}}

    def get_training_readiness(self, d):
        return [{"score": 41, "recoveryTime": 1260}]

    def get_max_metrics(self, d):
        return []


def rec(fake=None):
    return Recovery(GarminSource(Cache(":memory:"), api=fake or FakeGarmin()))


def test_sleep_range_with_missing_night():
    r = rec().sleep((T - timedelta(4)).isoformat(), (T - timedelta(2)).isoformat())
    assert [n["recorded"] for n in r["nights"]] == [True, False, True]
    n = r["nights"][0]
    assert n["total"] == "7:30" and n["stages_min"]["deep"] == 90 and n["score"] == 80
    assert n["hrv_ms"] == 52.0


def test_hrv_and_rhr():
    h = rec().hrv("today")
    assert h["baseline_ms"] == [45, 58] and h["nights"][0]["last_night_avg_ms"] == 38
    assert rec().resting_hr("today")["avg"] == 48


def test_body_battery_and_stress():
    out = rec().body_battery_and_stress("today")
    assert out["body_battery"]["high"] == 95 and out["stress"]["avg"] == 28


def test_training_status():
    s = rec().training_status()
    assert s["status"] == "productive" and s["acute_load"] == 650
    assert s["vo2max_run"] == 52.4 and s["recovery_time_h"] == 21.0


def test_readiness_labels():
    r = rec().readiness_today()
    assert r["sleep"]["label"] == "below baseline"           # 60 vs 80
    assert r["hrv"]["label"] == "below baseline"             # 38 vs 45-58
    assert r["resting_hr"]["label"] == "normal"              # 48 vs 47 +/- 3
    assert r["body_battery"]["label"] == "above baseline"    # 95 vs 80
    assert r["yesterday_load"]["load"] == 300
    assert r["yesterday_load"]["label"] == "above baseline"  # 300 vs ~11/day


def test_responses_are_cached():
    fake = FakeGarmin()
    r = rec(fake)
    r.sleep("today")
    r.sleep("today")
    assert len(fake.calls) == 1


def test_missing_tokens_message(tmp_path, monkeypatch):
    from common import config
    monkeypatch.setattr(config, "GARMIN_TOKEN_DIR", str(tmp_path / "none"))
    r = Recovery(GarminSource(Cache(":memory:")))
    with pytest.raises(GarminAuthError, match="auth_garmin.py"):
        r.sleep("today")


def test_expired_session_message():
    from garminconnect import GarminConnectAuthenticationError

    class Expired(FakeGarmin):
        def get_sleep_data(self, d):
            raise GarminConnectAuthenticationError("401")
    with pytest.raises(GarminAuthError, match="auth_garmin.py"):
        rec(Expired()).sleep("today")

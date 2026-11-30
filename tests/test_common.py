from datetime import date

import pytest

from common import timeutil, units, zones


def test_paces_and_distances():
    assert units.pace_min_per_mile(4.4704) == "6:00"          # 10 mph = 6:00/mi
    assert units.swim_pace_per_100yd(0.9144 / 1.5) == "2:30"  # 100 yd in 150 s
    assert units.mph(8.9408) == 20.0
    assert units.meters_to_miles(1609.344) == 1.0
    assert units.meters_to_yards(1828.8) == 2000
    assert units.pace_min_per_mile(0) is None
    assert units.pace_min_per_mile(None) is None


def test_sport_mapping():
    assert units.strava_sport("VirtualRide") == "bike"
    assert units.strava_sport("TrailRun") == "run"
    assert units.strava_sport("Swim") == "swim"
    assert units.strava_sport("WeightTraining") == "other"
    assert units.garmin_sport("lap_swimming") == "swim"
    assert units.garmin_sport("indoor_cycling") == "bike"
    assert units.garmin_sport("treadmill_running") == "run"
    assert units.garmin_sport("strength_training") == "other"


def test_parse_date():
    assert timeutil.parse_date("2027-01-15") == date(2027, 1, 15)
    assert timeutil.parse_date("today") == timeutil.today()
    with pytest.raises(ValueError):
        timeutil.parse_date("Jan 15")


def test_range_epochs_are_central_time():
    start, end = timeutil.range_epochs(date(2026, 12, 1), date(2026, 12, 1))
    assert end - start == 86400
    from datetime import datetime, timezone
    assert start == datetime(2026, 12, 1, 6, tzinfo=timezone.utc).timestamp()  # 00:00 CST


def test_lthr_zones():
    z = zones.hr_zones({"threshold_hr": 160})
    assert z["zones"] == [[0, 135], [136, 143], [144, 151], [152, 159], [160, None]]


def test_maxhr_and_strava_zones():
    assert zones.hr_zones({"max_hr": 190})["zones"][1] == [114, 132]
    strava = [{"min": 0, "max": 120}, {"min": 120, "max": 150}, {"min": 150, "max": -1}]
    z = zones.hr_zones({}, strava)
    assert z["zones"][-1] == [150, None]
    assert zones.hr_zones({}) is None


def test_time_in_zones_caps_pauses():
    zs = [[0, 135], [136, 143], [144, 151], [152, 159], [160, None]]
    times = [0, 1, 2, 3, 300]       # 297 s pause before the last sample
    hrs = [130, 140, 140, 165, 165]
    assert zones.time_in_zones(times, hrs, zs) == [1, 2, 0, 0, 10]


def test_save_and_load_zones(tmp_path):
    p = tmp_path / "zones.json"
    zones.save_zones({"max_hr": 192, "ftp": None, "bogus": 1}, p)
    zones.save_zones({"ftp": 230}, p)
    stored = zones.load_zones(p)
    assert stored["max_hr"] == 192 and stored["ftp"] == 230 and "bogus" not in stored

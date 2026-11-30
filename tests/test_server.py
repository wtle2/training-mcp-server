import asyncio
import json

import server

EXPECTED = {"list_activities", "get_activity", "weekly_summary", "get_sleep", "get_hrv", "get_resting_hr",
            "get_body_battery_and_stress", "get_training_status", "readiness_today", "set_zones",
            "get_zones", "compare_to_target"}


def test_all_tools_registered_with_params():
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    assert set(tools) == EXPECTED
    props = tools["list_activities"].input_schema["properties"]
    assert {"start_date", "end_date", "sport"} <= set(props)


def test_errors_become_json_not_crashes(monkeypatch):
    from strava import StravaAuthError

    @server.safe
    def boom():
        raise StravaAuthError("No Strava tokens found.")
    out = json.loads(boom())
    assert out["error"].startswith("No Strava tokens") and "auth_strava.py" in out["fix"]

    @server.safe
    def bad_date():
        from common.timeutil import parse_date
        parse_date("next tuesday")
    assert "YYYY-MM-DD" in json.loads(bad_date())["error"]


def test_set_and_get_zones():
    out = json.loads(server.set_zones(threshold_hr=165, easy_pace="9:45", css_per_100yd="1:50"))
    assert out["saved"]["threshold_hr"] == 165
    assert json.loads(server.set_zones(easy_pace="fast"))["error"]

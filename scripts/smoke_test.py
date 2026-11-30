"""Call every tool once against your real Strava and Garmin accounts.

Run after both auth scripts:  uv run scripts/smoke_test.py
Uses about 10-20 Strava requests the first time (well under the 100 / 15 min limit);
re-runs mostly hit the local cache.
"""

from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server  # noqa: E402
from common import timeutil  # noqa: E402


def show(name: str, raw: str) -> tuple[bool, dict]:
    data = json.loads(raw)
    ok = "error" not in data
    text = json.dumps(data, separators=(",", ":"))
    print(f"[{'OK ' if ok else 'ERR'}] {name}: {text[:400]}{'...' if len(text) > 400 else ''}\n")
    return ok, data


def main() -> int:
    t = timeutil.today()
    week_ago = (t - timedelta(days=6)).isoformat()
    results = []

    ok, acts = show("list_activities (last 7 days)", server.list_activities(week_ago, t.isoformat()))
    results.append(ok)
    act_id = None
    if ok and acts.get("activities"):
        with_hr = [a for a in acts["activities"] if a.get("avg_hr")]
        act_id = (with_hr or acts["activities"])[-1]["id"]

    if act_id:
        results.append(show(f"get_activity({act_id})", server.get_activity(act_id))[0])
        results.append(show("compare_to_target", server.compare_to_target(act_id, "HR under 155"))[0])
    else:
        print("[SKIP] get_activity / compare_to_target: no activities in the last 7 days\n")

    results.append(show("weekly_summary (this week)", server.weekly_summary())[0])
    results.append(show("get_sleep (last 3 nights)", server.get_sleep((t - timedelta(2)).isoformat(), "today"))[0])
    results.append(show("get_hrv (last 3 nights)", server.get_hrv((t - timedelta(2)).isoformat(), "today"))[0])
    results.append(show("get_resting_hr (last 7 days)", server.get_resting_hr(week_ago, "today"))[0])
    results.append(show("get_body_battery_and_stress (yesterday)", server.get_body_battery_and_stress("yesterday"))[0])
    results.append(show("get_training_status", server.get_training_status())[0])
    results.append(show("readiness_today", server.readiness_today())[0])
    results.append(show("get_zones", server.get_zones())[0])

    passed = sum(results)
    print(f"{passed}/{len(results)} tools answered without an error.")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())

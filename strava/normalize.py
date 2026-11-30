"""Turn Strava JSON into the compact shape the tools return.

Keys starting with "_" are raw numbers used for totals; `public()` strips them before output."""

from __future__ import annotations

from common import units, zones
from common.timeutil import to_local


def summary(act: dict) -> dict:
    sport = units.strava_sport(act.get("sport_type") or act.get("type"))
    start = to_local(act.get("start_date"))
    has_hr = bool(act.get("has_heartrate")) and act.get("average_heartrate") is not None
    watts = act.get("average_watts") if act.get("device_watts") or sport == "bike" else None
    out = {
        "id": str(act["id"]),
        "source": "strava",
        "date": start.date().isoformat() if start else None,
        "start": start.strftime("%H:%M") if start else None,
        "sport": sport,
        "type": act.get("sport_type") or act.get("type"),
        "name": act.get("name"),
        "duration": units.hms(act.get("moving_time")),
        "elapsed": units.hms(act.get("elapsed_time")),
        **units.distance_fields(sport, act.get("distance")),
        "avg_hr": units.rnd(act.get("average_heartrate"), 0) if has_hr else None,
        "max_hr": units.rnd(act.get("max_heartrate"), 0) if has_hr else None,
        **units.speed_fields(sport, act.get("average_speed")),
        "avg_power": units.rnd(watts, 0),
        "norm_power": units.rnd(act.get("weighted_average_watts"), 0),
        "elevation_ft": units.meters_to_feet(act.get("total_elevation_gain")) if sport != "swim" else None,
        "relative_effort": act.get("suffer_score"),
        "_sport": sport,
        "_moving_s": act.get("moving_time") or 0,
        "_distance_m": act.get("distance") or 0,
        "_has_hr": has_hr,
    }
    return out


def lap(sport: str, lp: dict, index: int) -> dict:
    return {
        "lap": lp.get("lap_index") or lp.get("split") or index,
        "duration": units.hms(lp.get("moving_time") or lp.get("elapsed_time")),
        **units.distance_fields(sport, lp.get("distance")),
        **units.speed_fields(sport, lp.get("average_speed")),
        "avg_hr": units.rnd(lp.get("average_heartrate"), 0),
        "max_hr": units.rnd(lp.get("max_heartrate"), 0),
        "avg_power": units.rnd(lp.get("average_watts"), 0),
    }


def detail(act: dict, streams: dict, hr_zones: dict | None) -> dict:
    out = summary(act)
    sport = out["_sport"]
    out["description"] = act.get("description") or None
    out["calories"] = act.get("calories")
    out["device"] = act.get("device_name")
    out["laps"] = [lap(sport, lp, i + 1) for i, lp in enumerate(act.get("laps") or [])]
    if sport == "run":
        out["mile_splits"] = [lap(sport, sp, i + 1) for i, sp in enumerate(act.get("splits_standard") or [])]
    out["hr_zones"] = zone_block(streams, hr_zones)
    return out


def zone_block(streams: dict, hr_zones: dict | None) -> dict | None:
    hrs, times = streams.get("heartrate"), streams.get("time")
    if not hrs or not times:
        return None
    if not hr_zones:
        return {"note": "No HR zones known. Call set_zones(max_hr=..., threshold_hr=...)."}
    secs = zones.time_in_zones(times, hrs, hr_zones["zones"])
    return {"model": hr_zones["model"], "zones": zones.zone_report(secs, hr_zones["zones"]),
            "_seconds": secs}


def public(obj):
    """Drop private '_' keys recursively."""
    if isinstance(obj, dict):
        return {k: public(v) for k, v in obj.items() if not k.startswith("_")}
    if isinstance(obj, list):
        return [public(v) for v in obj]
    return obj

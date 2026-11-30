"""Garmin JSON → compact output. Garmin's field names are undocumented, so every read is defensive."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from common import units
from common.config import TZ


def _g(d: Any, *path, default=None):
    for p in path:
        if isinstance(d, dict):
            d = d.get(p)
        elif isinstance(d, list) and isinstance(p, int) and -len(d) <= p < len(d):
            d = d[p]
        else:
            return default
        if d is None:
            return default
    return d


def _flatten_activity(act: dict) -> dict:
    """get_activity() nests numbers under summaryDTO; the list endpoint doesn't."""
    flat = dict(act)
    flat.update(act.get("summaryDTO") or {})
    if "activityType" not in flat and "activityTypeDTO" in act:
        flat["activityType"] = act["activityTypeDTO"]
    return flat


def _local_start(a: dict) -> datetime | None:
    s = a.get("startTimeLocal")
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace(" ", "T")[:19]).replace(tzinfo=TZ)
    except ValueError:
        return None


def activity_summary(act: dict) -> dict:
    a = _flatten_activity(act)
    type_key = _g(a, "activityType", "typeKey")
    sport = units.garmin_sport(type_key)
    start = _local_start(a)
    moving = a.get("movingDuration") or a.get("duration")
    avg_hr = a.get("averageHR") or a.get("averageHeartRate")
    return {
        "id": f"garmin:{a.get('activityId')}",
        "source": "garmin",
        "date": start.date().isoformat() if start else None,
        "start": start.strftime("%H:%M") if start else None,
        "sport": sport,
        "type": type_key,
        "name": a.get("activityName"),
        "duration": units.hms(moving),
        "elapsed": units.hms(a.get("elapsedDuration") or a.get("duration")),
        **units.distance_fields(sport, a.get("distance")),
        "avg_hr": units.rnd(avg_hr, 0),
        "max_hr": units.rnd(a.get("maxHR") or a.get("maxHeartRate"), 0),
        **units.speed_fields(sport, a.get("averageSpeed")),
        "avg_power": units.rnd(a.get("avgPower") or a.get("averagePower"), 0),
        "norm_power": units.rnd(a.get("normPower") or a.get("normalizedPower"), 0),
        "elevation_ft": units.meters_to_feet(a.get("elevationGain")) if sport != "swim" else None,
        "training_load": units.rnd(a.get("activityTrainingLoad"), 0),
        "_sport": sport,
        "_moving_s": moving or 0,
        "_distance_m": a.get("distance") or 0,
        "_has_hr": avg_hr is not None,
        "_load": a.get("activityTrainingLoad") or 0,
    }


def activity_detail(act: dict, splits: dict | None, hr_zones: list | None) -> dict:
    out = activity_summary(act)
    sport = out["_sport"]
    laps = []
    for i, lp in enumerate(_g(splits, "lapDTOs", default=[]) or []):
        laps.append({
            "lap": lp.get("lapIndex") or i + 1,
            "duration": units.hms(lp.get("movingDuration") or lp.get("duration")),
            **units.distance_fields(sport, lp.get("distance")),
            **units.speed_fields(sport, lp.get("averageSpeed")),
            "avg_hr": units.rnd(lp.get("averageHR"), 0),
            "max_hr": units.rnd(lp.get("maxHR"), 0),
            "avg_power": units.rnd(lp.get("averagePower"), 0),
        })
    out["laps"] = laps
    out["hr_zones"] = None
    if hr_zones:
        total = sum(z.get("secsInZone") or 0 for z in hr_zones) or 1
        out["hr_zones"] = {"model": "Garmin watch zones", "zones": [
            {"zone": z.get("zoneNumber"), "range_bpm": f"{z.get('zoneLowBoundary')}+",
             "minutes": round((z.get("secsInZone") or 0) / 60, 1),
             "pct": round(100 * (z.get("secsInZone") or 0) / total, 1)} for z in hr_zones],
            "_seconds": [int(z.get("secsInZone") or 0) for z in hr_zones]}
    return out


# -- recovery ----------------------------------------------------------------------------
def _minutes(sec) -> int | None:
    return None if sec is None else int(round(sec / 60))


def sleep(day: str, raw: dict | None) -> dict:
    dto = _g(raw, "dailySleepDTO") or {}
    total = dto.get("sleepTimeSeconds")
    if not total:
        return {"date": day, "recorded": False}
    return {
        "date": day,
        "recorded": True,
        "total": units.hms(total)[:-3],
        "total_min": _minutes(total),
        "stages_min": {"deep": _minutes(dto.get("deepSleepSeconds")),
                       "light": _minutes(dto.get("lightSleepSeconds")),
                       "rem": _minutes(dto.get("remSleepSeconds")),
                       "awake": _minutes(dto.get("awakeSleepSeconds"))},
        "score": _g(dto, "sleepScores", "overall", "value"),
        "quality": _g(dto, "sleepScores", "overall", "qualifierKey"),
        "hrv_ms": raw.get("avgOvernightHrv") if isinstance(raw, dict) else None,
        "hrv_status": raw.get("hrvStatus") if isinstance(raw, dict) else None,
        "resting_hr": raw.get("restingHeartRate") if isinstance(raw, dict) else None,
        "avg_respiration": dto.get("averageRespirationValue"),
        "bed": _ts_local(dto.get("sleepStartTimestampGMT")),
        "wake": _ts_local(dto.get("sleepEndTimestampGMT")),
    }


def _ts_local(ms) -> str | None:
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, TZ).strftime("%H:%M")


def hrv(day: str, raw: dict | None) -> dict:
    s = _g(raw, "hrvSummary")
    if not s or s.get("lastNightAvg") is None:
        return {"date": day, "recorded": False}
    base = s.get("baseline") or {}
    return {
        "date": day,
        "recorded": True,
        "last_night_avg_ms": s.get("lastNightAvg"),
        "last_night_5min_high_ms": s.get("lastNight5MinHigh"),
        "weekly_avg_ms": s.get("weeklyAvg"),
        "baseline_ms": ([base.get("balancedLow"), base.get("balancedUpper")]
                        if base.get("balancedLow") is not None else None),
        "status": s.get("status"),
    }


def resting_hr(day: str, raw: dict | None) -> dict:
    rhr = _g(raw, "restingHeartRate")
    return {"date": day, "resting_hr": rhr,
            "seven_day_avg": _g(raw, "lastSevenDaysAvgRestingHeartRate")} if rhr else \
        {"date": day, "recorded": False}


def body_battery_day(raw_day: dict | None) -> dict:
    vals = [v[1] for v in (_g(raw_day, "bodyBatteryValuesArray") or [])
            if isinstance(v, list) and len(v) > 1 and v[1] is not None]
    return {"charged": _g(raw_day, "charged"), "drained": _g(raw_day, "drained"),
            "high": max(vals) if vals else None, "low": min(vals) if vals else None,
            "latest": vals[-1] if vals else None}


def stress(raw: dict | None) -> dict:
    return {"avg": _g(raw, "avgStressLevel"), "max": _g(raw, "maxStressLevel")}


def _primary(map_: dict | None) -> dict:
    """Garmin keys some metrics by device id; prefer the primary training device."""
    if not isinstance(map_, dict) or not map_:
        return {}
    for v in map_.values():
        if isinstance(v, dict) and v.get("primaryTrainingDevice"):
            return v
    return next((v for v in map_.values() if isinstance(v, dict)), {})


def training_status(raw: dict | None, readiness: Any, max_metrics: Any) -> dict:
    ts = _primary(_g(raw, "mostRecentTrainingStatus", "latestTrainingStatusData"))
    acute = ts.get("acuteTrainingLoadDTO") or {}
    bal = _primary(_g(raw, "mostRecentTrainingLoadBalance", "metricsTrainingLoadBalanceDTOMap"))
    vo2 = _g(raw, "mostRecentVO2Max") or {}
    mm = max_metrics[0] if isinstance(max_metrics, list) and max_metrics else (max_metrics or {})
    rd = readiness[0] if isinstance(readiness, list) and readiness else (readiness or {})
    run_vo2 = _g(vo2, "generic", "vo2MaxPreciseValue") or _g(mm, "generic", "vo2MaxPreciseValue")
    bike_vo2 = _g(vo2, "cycling", "vo2MaxPreciseValue") or _g(mm, "cycling", "vo2MaxPreciseValue")
    rec_min = rd.get("recoveryTime") if isinstance(rd, dict) else None
    phrase = ts.get("trainingStatusFeedbackPhrase")
    return {
        "status": phrase.rsplit("_", 1)[0].lower() if isinstance(phrase, str) else None,
        "acute_load": acute.get("dailyTrainingLoadAcute"),
        "chronic_load": acute.get("dailyTrainingLoadChronic"),
        "acute_chronic_ratio": acute.get("dailyAcuteChronicWorkloadRatio"),
        "load_status": acute.get("acwrStatus"),
        "load_balance": {"aerobic_low": bal.get("monthlyLoadAerobicLow"),
                         "aerobic_high": bal.get("monthlyLoadAerobicHigh"),
                         "anaerobic": bal.get("monthlyLoadAnaerobic"),
                         "feedback": bal.get("trainingBalanceFeedbackPhrase")} if bal else None,
        "vo2max_run": units.rnd(run_vo2, 1),
        "vo2max_bike": units.rnd(bike_vo2, 1),
        "training_readiness": rd.get("score") if isinstance(rd, dict) else None,
        "recovery_time_h": round(rec_min / 60, 1) if rec_min is not None else None,
    }

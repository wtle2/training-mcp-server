"""Unit conversions: miles, min/mi, mph, yards, min/100yd."""

from __future__ import annotations

METERS_PER_MILE = 1609.344
METERS_PER_YARD = 0.9144
FEET_PER_METER = 3.28084

SPORTS = ("swim", "bike", "run")

_STRAVA_SPORTS = {
    "swim": {"Swim", "OpenWaterSwim"},
    "bike": {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "EBikeRide",
             "EMountainBikeRide", "Velomobile", "Handcycle"},
    "run": {"Run", "TrailRun", "VirtualRun"},
}
_GARMIN_SPORTS = {
    "swim": ("swim",),
    "bike": ("cycl", "biking", "ride", "bike"),
    "run": ("run",),
}


def strava_sport(sport_type: str | None) -> str:
    for sport, names in _STRAVA_SPORTS.items():
        if sport_type in names:
            return sport
    return "other"


def garmin_sport(type_key: str | None) -> str:
    key = (type_key or "").lower()
    for sport, needles in _GARMIN_SPORTS.items():
        if any(n in key for n in needles):
            return sport
    return "other"


def rnd(x: float | None, nd: int = 1) -> float | None:
    return None if x is None else round(x, nd)


def meters_to_miles(m: float | None) -> float | None:
    return None if m is None else round(m / METERS_PER_MILE, 2)


def meters_to_yards(m: float | None) -> int | None:
    return None if m is None else int(round(m / METERS_PER_YARD))


def meters_to_feet(m: float | None) -> int | None:
    return None if m is None else int(round(m * FEET_PER_METER))


def _mmss(seconds: float) -> str:
    total = int(round(seconds))
    return f"{total // 60}:{total % 60:02d}"


def pace_min_per_mile(mps: float | None) -> str | None:
    if not mps or mps <= 0:
        return None
    return _mmss(METERS_PER_MILE / mps)


def swim_pace_per_100yd(mps: float | None) -> str | None:
    if not mps or mps <= 0:
        return None
    return _mmss(100 * METERS_PER_YARD / mps)


def mph(mps: float | None) -> float | None:
    if not mps or mps <= 0:
        return None
    return round(mps * 3600 / METERS_PER_MILE, 1)


def hms(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def parse_pace(text: str) -> float:
    """'8:30' (min/mi) -> seconds per mile."""
    parts = text.strip().split(":")
    if len(parts) == 1:
        return float(parts[0]) * 60
    return int(parts[0]) * 60 + float(parts[1])


def distance_fields(sport: str, meters: float | None) -> dict:
    if sport == "swim":
        return {"distance_yd": meters_to_yards(meters)}
    return {"distance_mi": meters_to_miles(meters)}


def speed_fields(sport: str, mps: float | None) -> dict:
    """Pace or speed in the unit that sport is usually discussed in."""
    if sport == "swim":
        return {"pace_per_100yd": swim_pace_per_100yd(mps)}
    if sport == "bike":
        return {"speed_mph": mph(mps)}
    if sport == "run":
        return {"pace_per_mi": pace_min_per_mile(mps)}
    return {"pace_per_mi": pace_min_per_mile(mps), "speed_mph": mph(mps)}

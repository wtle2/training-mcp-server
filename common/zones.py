"""Training zones: stored numbers in data/zones.json, HR zone boundaries, time in zone."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from common import config

ZONE_FIELDS = ("max_hr", "threshold_hr", "easy_pace", "css_per_100yd", "ftp")

# Upper bounds of zones 1-4 as fractions; zone 5 is everything above.
LTHR_BOUNDS = (0.85, 0.90, 0.95, 1.00)  # Friel-style, % of lactate threshold HR
MAXHR_BOUNDS = (0.60, 0.70, 0.80, 0.90)  # % of max HR


def load_zones(path: Path | None = None) -> dict:
    path = path or config.ZONES_PATH
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_zones(updates: dict, path: Path | None = None) -> dict:
    path = path or config.ZONES_PATH
    current = load_zones(path)
    for key, value in updates.items():
        if key in ZONE_FIELDS and value is not None:
            current[key] = value
    current["updated"] = datetime.now(config.TZ).isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def hr_zones(cfg: dict, strava_zones: list[dict] | None = None) -> dict | None:
    """Return {"model": str, "zones": [[lo, hi], ...]} with 5 zones (hi=None for the top zone).

    Order of preference: threshold_hr, max_hr, Strava athlete zones."""
    if cfg.get("threshold_hr"):
        return {"model": f"LTHR {cfg['threshold_hr']} (85/90/95/100%)",
                "zones": _from_bounds(float(cfg["threshold_hr"]), LTHR_BOUNDS)}
    if cfg.get("max_hr"):
        return {"model": f"max HR {cfg['max_hr']} (60/70/80/90%)",
                "zones": _from_bounds(float(cfg["max_hr"]), MAXHR_BOUNDS)}
    if strava_zones:
        zones = []
        for z in strava_zones:
            hi = z.get("max")
            zones.append([z.get("min", 0), None if hi in (None, -1) else hi])
        return {"model": "Strava athlete zones", "zones": zones}
    return None


def _from_bounds(ref: float, bounds: tuple[float, ...]) -> list[list[int | None]]:
    edges = [int(round(ref * b)) for b in bounds]
    zones: list[list[int | None]] = []
    lo = 0
    for e in edges:
        zones.append([lo, e - 1])
        lo = e
    zones.append([lo, None])
    return zones


def zone_index(hr: float, zones: list[list[int | None]]) -> int:
    for i, (_lo, hi) in enumerate(zones):
        if hi is None or hr <= hi:
            return i
    return len(zones) - 1


def time_in_zones(times: list[float], hrs: list[float], zones: list[list[int | None]],
                  max_gap: float = 10.0) -> list[int]:
    """Seconds in each zone from a time/HR stream. Gaps (pauses) are capped at max_gap."""
    secs = [0.0] * len(zones)
    for i in range(len(times) - 1):
        hr = hrs[i]
        if hr is None or hr <= 0:
            continue
        dt = min(max(times[i + 1] - times[i], 0), max_gap)
        secs[zone_index(hr, zones)] += dt
    return [int(round(s)) for s in secs]


def zone_report(seconds: list[int], zones: list[list[int | None]]) -> list[dict]:
    total = sum(seconds) or 1
    out = []
    for i, (s, (lo, hi)) in enumerate(zip(seconds, zones)):
        out.append({"zone": i + 1, "range_bpm": f"{lo}-{hi}" if hi is not None else f"{lo}+",
                    "minutes": round(s / 60, 1), "pct": round(100 * s / total, 1)})
    return out

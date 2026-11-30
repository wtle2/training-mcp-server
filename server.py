"""Training data MCP server (stdio): Garmin workouts and recovery (Strava fallback), training zones.

Run: uv run server.py
"""

from __future__ import annotations

import functools
import json
import logging
import sys

from mcp.server.mcpserver import MCPServer

from cache import Cache
from common import config, zones
from garmin import GarminAuthError, GarminError, GarminSource
from recovery import Recovery
from strava import StravaAuthError, StravaClient, StravaError
from strava.client import StravaRateLimited
from workouts import BothSourcesFailed, Workouts

logging.basicConfig(stream=sys.stderr, level=logging.WARNING)  # stdout belongs to MCP

INSTRUCTIONS = f"""{config.race_line()} Dates are YYYY-MM-DD in {config.TZ_NAME} ('today' and
'yesterday' also work). Distances are miles (swims in yards), run pace min/mi, swim pace
per 100 yd, bike speed mph. Workouts and recovery data come from Garmin (ids like 'garmin:123');
Strava is the fallback for workouts when Garmin fails (plain numeric ids). If a result has an 'error' and a
'fix', tell the athlete the fix (usually re-running an auth script)."""

mcp = MCPServer("training", instructions=INSTRUCTIONS)

_services: dict = {}


def services() -> tuple[Workouts, Recovery]:
    if not _services:
        config.ensure_data_dir()
        cache = Cache(config.CACHE_PATH)
        garmin = GarminSource(cache)
        _services["w"] = Workouts(StravaClient(cache), garmin)
        _services["r"] = Recovery(garmin)
    return _services["w"], _services["r"]


def _dump(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, default=str)


def _error(msg: str, fix: str | None = None, **extra) -> str:
    out = {"error": msg}
    if fix:
        out["fix"] = fix
    out.update(extra)
    return _dump(out)


STRAVA_FIX = "Run `uv run auth_strava.py` in the project folder."
GARMIN_FIX = "Run `uv run auth_garmin.py` in the project folder."


def safe(fn):
    """Turn every failure into a short JSON message instead of a crash."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return _dump(fn(*args, **kwargs))
        except BothSourcesFailed as exc:
            fixes = []
            if isinstance(exc.strava_exc, StravaAuthError):
                fixes.append(STRAVA_FIX)
            if isinstance(exc.garmin_exc, GarminAuthError):
                fixes.append(GARMIN_FIX)
            return _error("Neither Strava nor Garmin answered.", " Also: ".join(fixes) or None,
                          strava=str(exc.strava_exc), garmin=str(exc.garmin_exc))
        except StravaAuthError as exc:
            return _error(str(exc), STRAVA_FIX)
        except StravaRateLimited as exc:
            return _error(str(exc), "Wait for the Strava limit window to reset; cached data still works.")
        except GarminAuthError as exc:
            return _error(str(exc), GARMIN_FIX)
        except (GarminError, StravaError) as exc:
            return _error(str(exc))
        except ValueError as exc:
            return _error(str(exc))
        except Exception as exc:  # last resort: never crash the server
            logging.exception("tool %s failed", fn.__name__)
            return _error(f"Unexpected {type(exc).__name__}: {exc}")
    return wrapper


# -- workouts ---------------------------------------------------------------------------
@mcp.tool()
@safe
def list_activities(start_date: str, end_date: str | None = None, sport: str | None = None):
    """Workouts between two dates (inclusive). sport: swim, bike, run, or other.
    Returns date, sport, name, duration, distance, avg/max HR, pace or speed, power, elevation."""
    return services()[0].list_activities(start_date, end_date, sport)


@mcp.tool()
@safe
def get_activity(activity_id: str):
    """Full detail for one workout: laps, mile splits (runs), pace/HR per lap, time in HR zones.
    Use an id from list_activities: 'garmin:<id>', or a Strava id when Garmin was down."""
    return services()[0].get_activity(activity_id)


@mcp.tool()
@safe
def weekly_summary(week_start: str | None = None):
    """Hours, distance and sessions per sport (swim, bike, run) and time in each HR zone for the
    7 days starting week_start (default: this week's Monday)."""
    return services()[0].weekly_summary(week_start)


# -- recovery ---------------------------------------------------------------------------
@mcp.tool()
@safe
def get_sleep(start_date: str, end_date: str | None = None):
    """Nightly sleep (Garmin): total, stages, sleep score, overnight HRV. Max 31 nights per call."""
    return services()[1].sleep(start_date, end_date)


@mcp.tool()
@safe
def get_hrv(start_date: str, end_date: str | None = None):
    """Nightly HRV average, weekly average, baseline range and Garmin HRV status."""
    return services()[1].hrv(start_date, end_date)


@mcp.tool()
@safe
def get_resting_hr(start_date: str, end_date: str | None = None):
    """Daily resting heart rate with Garmin's 7-day average."""
    return services()[1].resting_hr(start_date, end_date)


@mcp.tool()
@safe
def get_body_battery_and_stress(date: str):
    """Body Battery (charged, drained, high, low, latest) and stress (avg, max) for one day."""
    return services()[1].body_battery_and_stress(date)


@mcp.tool()
@safe
def get_training_status():
    """Garmin training status, acute/chronic load, load balance, VO2 max, readiness and recovery time."""
    return services()[1].training_status()


@mcp.tool()
@safe
def readiness_today():
    """One view of today's readiness: last night's sleep, HRV vs baseline, resting HR vs 7-day
    average, Body Battery, and yesterday's training load, each labeled normal / below baseline /
    above baseline."""
    return services()[1].readiness_today()


# -- training plan helpers --------------------------------------------------------------------
@mcp.tool()
@safe
def set_zones(max_hr: int | None = None, threshold_hr: int | None = None, easy_pace: str | None = None,
              css_per_100yd: str | None = None, ftp: int | None = None):
    """Save training numbers locally. Only the values given are changed.
    easy_pace is min/mi like '9:45'; css_per_100yd like '1:45'; ftp in watts."""
    for name, val in (("easy_pace", easy_pace), ("css_per_100yd", css_per_100yd)):
        if val is not None:
            from common.units import parse_pace
            parse_pace(val)  # raises ValueError on junk
    saved = zones.save_zones({"max_hr": max_hr, "threshold_hr": threshold_hr, "easy_pace": easy_pace,
                              "css_per_100yd": css_per_100yd, "ftp": ftp})
    return {"saved": saved, "hr_zones": zones.hr_zones(saved)}


@mcp.tool()
@safe
def get_zones():
    """Current stored training numbers and the HR zones built from them."""
    cfg = zones.load_zones()
    hz = services()[0].hr_zones()
    note = None
    if not (cfg.get("threshold_hr") or cfg.get("max_hr")):
        note = ("No max_hr or threshold_hr stored; call set_zones. "
                + ("HR zones shown come from Strava." if hz else "No Strava zones available either."))
    return {"stored": cfg or None, "hr_zones": hz, "note": note}


@mcp.tool()
@safe
def compare_to_target(activity_id: str, target: str):
    """Check a workout against a target, e.g. 'easy run, HR under 155', 'HR 140-150',
    'pace 8:30-8:45', 'power 180-200', 'zone 2'. Reports % of time in range and whether
    the average met it."""
    return services()[0].compare_to_target(activity_id, target)


TOOLS = [list_activities, get_activity, weekly_summary, get_sleep, get_hrv, get_resting_hr,
         get_body_battery_and_stress, get_training_status, readiness_today, set_zones, get_zones,
         compare_to_target]


if __name__ == "__main__":
    mcp.run()

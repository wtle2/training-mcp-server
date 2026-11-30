"""Workout tools: Garmin first, Strava as the fallback."""

from __future__ import annotations

import re
from datetime import timedelta

from common import timeutil, units, zones
from garmin import GarminAuthError, GarminError, GarminSource
from garmin import normalize as gn
from strava import StravaAuthError, StravaClient, StravaError
from strava import normalize as sn

STRAVA_FAILURES = (StravaAuthError, StravaError)
GARMIN_FAILURES = (GarminAuthError, GarminError)


class BothSourcesFailed(Exception):
    def __init__(self, strava_exc: Exception, garmin_exc: Exception):
        self.strava_exc, self.garmin_exc = strava_exc, garmin_exc
        super().__init__(f"Strava: {strava_exc} | Garmin: {garmin_exc}")


class Workouts:
    def __init__(self, strava: StravaClient, garmin: GarminSource):
        self.strava, self.garmin = strava, garmin

    # -- helpers -----------------------------------------------------------------------
    def hr_zones(self) -> dict | None:
        cfg = zones.load_zones()
        if cfg.get("threshold_hr") or cfg.get("max_hr"):
            return zones.hr_zones(cfg)
        return zones.hr_zones(cfg, self.strava.get_athlete_zones())

    def _summaries(self, start, end) -> tuple[list[dict], str, str | None]:
        """Garmin first; Strava only if Garmin fails. Returns (items, source, fallback_reason)."""
        try:
            acts = self.garmin.activities(start, end)
            return [gn.activity_summary(a) for a in acts], "garmin", None
        except GARMIN_FAILURES as g_exc:
            try:
                acts = self.strava.list_activities(start, end)
            except STRAVA_FAILURES as s_exc:
                raise BothSourcesFailed(s_exc, g_exc) from s_exc
            return [sn.summary(a) for a in acts], "strava", str(g_exc)

    # -- tools -------------------------------------------------------------------------
    def list_activities(self, start_date: str, end_date: str | None = None, sport: str | None = None) -> dict:
        start = timeutil.parse_date(start_date)
        end = timeutil.parse_date(end_date, default=start)
        items, source, garmin_error = self._summaries(start, end)
        if sport:
            want = sport.lower().strip()
            want = {"swimming": "swim", "cycling": "bike", "ride": "bike", "running": "run"}.get(want, want)
            items = [a for a in items if a["sport"] == want or (a.get("type") or "").lower() == want]
        items.sort(key=lambda a: (a["date"] or "", a["start"] or ""))
        out = {"range": [start.isoformat(), end.isoformat()], "source": source, "count": len(items),
               "activities": sn.public(items)}
        if garmin_error:
            out["garmin_error"] = garmin_error  # fell back to Strava
        return out

    def get_activity(self, activity_id: str) -> dict:
        aid = str(activity_id).strip().removeprefix("strava:")
        if aid.startswith("garmin:"):
            out = self._garmin_detail(aid.split(":", 1)[1])
            if out.get("date") is None:
                raise GarminError(f"No Garmin activity {aid}.")
            return sn.public(out)
        try:
            return sn.public(self._strava_detail(aid))
        except STRAVA_FAILURES as s_exc:
            try:
                out = self._garmin_detail(aid)
            except GARMIN_FAILURES as g_exc:
                raise BothSourcesFailed(s_exc, g_exc) from g_exc
            if out.get("date") is None:
                raise BothSourcesFailed(s_exc, GarminError(f"no Garmin activity {aid}"))
            out["strava_error"] = str(s_exc)
            return sn.public(out)

    def _strava_detail(self, aid: str) -> dict:
        act = self.strava.get_activity(aid)
        streams = self.strava.get_streams(aid) if act.get("has_heartrate") else {}
        return sn.detail(act, streams, self.hr_zones() if streams else None)

    def _garmin_detail(self, gid: str) -> dict:
        act = self.garmin.activity(gid) or {}
        if not act:
            return {"id": f"garmin:{gid}", "date": None}
        return gn.activity_detail(act, self.garmin.splits(gid), self.garmin.hr_in_zones(gid))

    def weekly_summary(self, week_start: str | None = None) -> dict:
        start = timeutil.parse_date(week_start, default=timeutil.week_monday(timeutil.today()))
        end = start + timedelta(days=6)
        items, source, garmin_error = self._summaries(start, end)
        hz = self.hr_zones() if source == "strava" else None

        sports: dict[str, dict] = {}
        zone_totals: list[int] = []
        zone_model = None
        no_hr = 0
        for a in items:
            s = sports.setdefault(a["sport"], {"sessions": 0, "_s": 0, "_m": 0})
            s["sessions"] += 1
            s["_s"] += a["_moving_s"]
            s["_m"] += a["_distance_m"]
            secs, model = self._zone_seconds(a, hz)
            if secs is None:
                no_hr += 1
                continue
            zone_model = zone_model or model
            if len(zone_totals) < len(secs):
                zone_totals += [0] * (len(secs) - len(zone_totals))
            for i, v in enumerate(secs):
                zone_totals[i] += v

        per_sport = {}
        for name in [*units.SPORTS, "other"]:
            if name not in sports:
                continue
            s = sports[name]
            row = {"sessions": s["sessions"], "hours": round(s["_s"] / 3600, 2)}
            row.update(units.distance_fields(name, s["_m"]))
            per_sport[name] = row
        total_s = sum(s["_s"] for s in sports.values())
        zone_out = None
        if zone_totals:
            bounds = hz["zones"] if hz else [[None, None]] * len(zone_totals)
            tot = sum(zone_totals) or 1
            zone_out = {"model": zone_model, "zones": [
                {"zone": i + 1,
                 "range_bpm": (f"{lo}-{hi}" if hi is not None else f"{lo}+") if lo is not None else None,
                 "hours": round(v / 3600, 2), "pct": round(100 * v / tot, 1)}
                for i, (v, (lo, hi)) in enumerate(zip(zone_totals, bounds))]}
        out = {"week": [start.isoformat(), end.isoformat()], "source": source,
               "total_hours": round(total_s / 3600, 2), "sessions": len(items), "by_sport": per_sport,
               "hr_zones": zone_out, "sessions_without_hr": no_hr}
        if garmin_error:
            out["garmin_error"] = garmin_error  # fell back to Strava
        return out

    def _zone_seconds(self, a: dict, hz: dict | None) -> tuple[list[int] | None, str | None]:
        if a["source"] == "garmin":
            raw = self.garmin.hr_in_zones(a["id"].split(":", 1)[1])
            if not raw:
                return None, None
            return [int(z.get("secsInZone") or 0) for z in raw], "Garmin watch zones"
        if not a["_has_hr"] or not hz:
            return None, None
        st = self.strava.get_streams(a["id"])
        if not st.get("heartrate") or not st.get("time"):
            return None, None
        return zones.time_in_zones(st["time"], st["heartrate"], hz["zones"]), hz["model"]

    # -- target check -----------------------------------------------------------------
    def compare_to_target(self, activity_id: str, target: str) -> dict:
        aid = str(activity_id).strip().removeprefix("strava:")
        spec = parse_target(target, self.hr_zones)
        if aid.startswith("garmin:"):
            gid = aid.split(":", 1)[1]
            act = self._garmin_detail(gid)
            if act.get("date") is None:
                raise GarminError(f"No Garmin activity {aid}.")
            series = self.garmin.streams(gid)
        else:
            try:
                raw = self.strava.get_activity(aid)
                act = sn.summary(raw)
                series = self.strava.get_streams(aid)
            except STRAVA_FAILURES as s_exc:
                try:
                    act = self._garmin_detail(aid)
                except GARMIN_FAILURES as g_exc:
                    raise BothSourcesFailed(s_exc, g_exc) from g_exc
                series = None
        return evaluate(spec, act, series, target)


# -- target parsing / evaluation -------------------------------------------------------------
_NUM = r"(\d+(?::\d{1,2})?(?:\.\d+)?)"


def _num(metric: str, text: str) -> float:
    return units.parse_pace(text) if metric == "pace" else float(text)


def parse_target(target: str, zone_source) -> dict:
    t = target.lower()
    zone_m = re.search(r"\b(?:zone|z)\s*([1-5])\b", t)
    if zone_m:
        hz = zone_source()
        if not hz:
            raise ValueError("Target uses a zone but no HR zones are set. Call set_zones first.")
        lo, hi = hz["zones"][int(zone_m.group(1)) - 1]
        return {"metric": "hr", "low": lo or None, "high": hi, "label": f"zone {zone_m.group(1)} ({hz['model']})"}

    if re.search(r"\b(hr|heart ?rate|bpm)\b", t):
        metric = "hr"
    elif re.search(r"\bpace\b|min/mi|/mi\b|/100", t):
        metric = "pace"
    elif re.search(r"\b(power|watts?)\b", t) or re.search(r"\d\s*w\b", t):
        metric = "power"
    elif re.search(r"\d+:\d{2}", t):
        metric = "pace"
    else:
        raise ValueError("Couldn't tell which number to check. Try 'HR under 155', 'pace 8:30-9:00', "
                         "'power 180-200', or 'zone 2'.")

    rng = re.search(_NUM + r"\s*(?:-|–|to|and)\s*" + _NUM, t)
    if rng:
        a, b = sorted((_num(metric, rng.group(1)), _num(metric, rng.group(2))))
        return {"metric": metric, "low": a, "high": b}
    m = re.search(r"(under|below|less than|<=?|max(?:imum)?|no more than|at most|cap(?:ped)? at)\s*" + _NUM, t)
    if m:
        return {"metric": metric, "low": None, "high": _num(metric, m.group(2))}
    m = re.search(r"(over|above|more than|>=?|min(?:imum)?|at least)\s*" + _NUM, t)
    if m:
        return {"metric": metric, "low": _num(metric, m.group(2)), "high": None}
    m = re.search(r"(?:at|around|@|~)?\s*" + _NUM + r"\s*(?:bpm|w|watts|/mi)?\s*$", t)
    if m:
        v = _num(metric, m.group(1))
        tol = 5 if metric != "pace" else 10
        return {"metric": metric, "low": v - tol, "high": v + tol}
    raise ValueError("Couldn't find the target number. Example: 'easy run, HR under 155'.")


def _series(spec: dict, sport: str, streams: dict | None) -> tuple[list[float], list[float]] | None:
    if not streams or not streams.get("time"):
        return None
    times = streams["time"]
    if spec["metric"] == "hr":
        vals = streams.get("heartrate")
    elif spec["metric"] == "power":
        vals = streams.get("watts")
    else:
        vel = streams.get("velocity_smooth")
        if not vel:
            return None
        per = 100 * units.METERS_PER_YARD if sport == "swim" else units.METERS_PER_MILE
        vals = [per / v if v and v > 0.5 else None for v in vel]  # seconds per mile (or /100yd)
    if not vals:
        return None
    return times, vals


def _fmt(metric: str, v):
    if v is None:
        return None
    if metric == "pace":
        total = int(round(v))
        return f"{total // 60}:{total % 60:02d}"
    return round(v)


def evaluate(spec: dict, act: dict, streams: dict | None, target: str) -> dict:
    metric, lo, hi = spec["metric"], spec["low"], spec["high"]
    sport = act.get("sport") or act.get("_sport") or "other"
    unit = {"hr": "bpm", "power": "W", "pace": "/100yd" if sport == "swim" else "/mi"}[metric]
    out = {"activity": {"id": act.get("id"), "name": act.get("name"), "date": act.get("date"), "sport": sport},
           "target": target, "metric": metric,
           "range": {"low": _fmt(metric, lo), "high": _fmt(metric, hi), "unit": unit}}
    if spec.get("label"):
        out["range"]["label"] = spec["label"]

    def in_range(v):
        return (lo is None or v >= lo) and (hi is None or v <= hi)

    s = _series(spec, sport, streams)
    avg = None
    if s:
        times, vals = s
        inside = above = below = total = 0.0
        weighted = 0.0
        for i in range(len(times) - 1):
            v = vals[i]
            if v is None:
                continue
            dt = min(max(times[i + 1] - times[i], 0), 30)  # Garmin samples can be ~5-10 s apart
            total += dt
            weighted += v * dt
            if in_range(v):
                inside += dt
            elif hi is not None and v > hi:
                above += dt
            else:
                below += dt
        if total:
            avg = weighted / total
            if metric == "pace":  # time-weighted pace is skewed; use distance/time instead
                avg = _summary_avg(metric, act) or avg
            out.update(pct_in_range=round(100 * inside / total, 1),
                       pct_above=round(100 * above / total, 1), pct_below=round(100 * below / total, 1))
    if avg is None:
        avg = _summary_avg(metric, act)
        out["pct_in_range"] = None
        out["note"] = "No second-by-second data for this metric; judged on the average only."
    if avg is None:
        out.update(average=None, average_met=None,
                   verdict=f"No {metric} data recorded for this activity.")
        return out
    met = in_range(avg)
    out["average"] = _fmt(metric, avg)
    out["average_met"] = met
    if metric == "pace":
        out["note_pace"] = "For pace, 'above' means slower than the range and 'below' means faster."
    pct = out.get("pct_in_range")
    out["verdict"] = (f"Average {_fmt(metric, avg)}{unit} {'met' if met else 'missed'} the target"
                      + (f"; {pct}% of the time in range." if pct is not None else "."))
    return out


def _summary_avg(metric: str, act: dict):
    if metric == "hr":
        return act.get("avg_hr")
    if metric == "power":
        return act.get("avg_power")
    p = act.get("pace_per_100yd") or act.get("pace_per_mi")
    return units.parse_pace(p) if p else None

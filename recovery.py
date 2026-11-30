"""Recovery tools (Garmin): sleep, HRV, resting HR, Body Battery, stress, status, readiness."""

from __future__ import annotations

from datetime import date, timedelta
from statistics import mean

from common import timeutil
from garmin import GarminAuthError, GarminError, GarminSource
from garmin import normalize as gn

MAX_DAYS = 31

NORMAL = "normal"
BELOW = "below baseline"
ABOVE = "above baseline"


def label(value, low, high) -> str | None:
    if value is None or low is None or high is None:
        return None
    if value < low:
        return BELOW
    if value > high:
        return ABOVE
    return NORMAL


def _days(start: str, end: str | None) -> list[date]:
    s = timeutil.parse_date(start)
    e = timeutil.parse_date(end, default=s)
    days = timeutil.date_range(s, e)
    if len(days) > MAX_DAYS:
        raise ValueError(f"range is {len(days)} days; ask for {MAX_DAYS} or fewer at a time")
    return days


class Recovery:
    def __init__(self, garmin: GarminSource):
        self.g = garmin

    def sleep(self, start: str, end: str | None = None) -> dict:
        nights = [gn.sleep(d.isoformat(), self.g.sleep(d)) for d in _days(start, end)]
        scored = [n["score"] for n in nights if n.get("score") is not None]
        mins = [n["total_min"] for n in nights if n.get("total_min")]
        return {"nights": nights, "avg_score": round(mean(scored)) if scored else None,
                "avg_total_min": round(mean(mins)) if mins else None,
                "note": "Garmin files a night under the date you woke up."}

    def hrv(self, start: str, end: str | None = None) -> dict:
        nights = [gn.hrv(d.isoformat(), self.g.hrv(d)) for d in _days(start, end)]
        recorded = [n for n in nights if n.get("recorded")]
        latest = recorded[-1] if recorded else None
        return {"nights": nights,
                "latest_weekly_avg_ms": latest.get("weekly_avg_ms") if latest else None,
                "baseline_ms": latest.get("baseline_ms") if latest else None,
                "status": latest.get("status") if latest else None}

    def resting_hr(self, start: str, end: str | None = None) -> dict:
        days = [gn.resting_hr(d.isoformat(), self.g.heart_rates(d)) for d in _days(start, end)]
        vals = [d["resting_hr"] for d in days if d.get("resting_hr")]
        return {"days": days, "avg": round(mean(vals), 1) if vals else None,
                "min": min(vals) if vals else None, "max": max(vals) if vals else None}

    def body_battery_and_stress(self, day: str) -> dict:
        d = timeutil.parse_date(day)
        bb_raw = self.g.body_battery(d, d) or []
        bb = gn.body_battery_day(bb_raw[0] if bb_raw else None)
        st = gn.stress(self.g.stress(d))
        recorded = any(v is not None for v in (*bb.values(), *st.values()))
        return {"date": d.isoformat(), "recorded": recorded, "body_battery": bb, "stress": st}

    def training_status(self) -> dict:
        d = timeutil.today()
        out = gn.training_status(self.g.training_status(d), self._soft(self.g.training_readiness, d),
                                 self._soft(self.g.max_metrics, d))
        out["date"] = d.isoformat()
        return out

    @staticmethod
    def _soft(fn, *args):
        try:
            return fn(*args)
        except GarminAuthError:
            raise
        except GarminError:
            return None

    # -- combined view --------------------------------------------------------------------
    def readiness_today(self) -> dict:
        t = timeutil.today()
        out: dict = {"date": t.isoformat()}
        parts = {
            "sleep": self._readiness_sleep,
            "hrv": self._readiness_hrv,
            "resting_hr": self._readiness_rhr,
            "body_battery": self._readiness_bb,
            "yesterday_load": self._readiness_load,
        }
        for name, fn in parts.items():
            try:
                out[name] = fn(t)
            except GarminAuthError:
                raise
            except Exception as exc:  # one missing piece shouldn't hide the rest
                out[name] = {"error": str(exc)}
        out["labels_explained"] = ("Each value vs its own baseline. Sleep, HRV and Body Battery: higher is "
                                   "better. Resting HR and load: 'above baseline' means more strain.")
        return out

    def _readiness_sleep(self, t: date) -> dict:
        last = gn.sleep(t.isoformat(), self.g.sleep(t))
        prior = [gn.sleep(d.isoformat(), self.g.sleep(d)) for d in timeutil.date_range(t - timedelta(7), t - timedelta(1))]
        if not last.get("recorded"):
            return {"recorded": False}
        res = {"total": last["total"], "score": last.get("score")}
        scores = [p["score"] for p in prior if p.get("score") is not None]
        mins = [p["total_min"] for p in prior if p.get("total_min")]
        if last.get("score") is not None and scores:
            b = mean(scores)
            res.update(baseline_score=round(b), label=label(last["score"], b * 0.9, b * 1.1))
        elif mins:
            b = mean(mins)
            res.update(baseline_min=round(b), label=label(last["total_min"], b * 0.9, b * 1.1))
        return res

    def _readiness_hrv(self, t: date) -> dict:
        h = gn.hrv(t.isoformat(), self.g.hrv(t))
        if not h.get("recorded"):
            return {"recorded": False}
        res = {"last_night_ms": h["last_night_avg_ms"], "weekly_avg_ms": h.get("weekly_avg_ms"),
               "garmin_status": h.get("status")}
        if h.get("baseline_ms"):
            lo, hi = h["baseline_ms"]
            res.update(baseline_ms=h["baseline_ms"], label=label(h["last_night_avg_ms"], lo, hi))
        elif h.get("weekly_avg_ms"):
            w = h["weekly_avg_ms"]
            res["label"] = label(h["last_night_avg_ms"], w * 0.9, w * 1.1)
        return res

    def _readiness_rhr(self, t: date) -> dict:
        r = gn.resting_hr(t.isoformat(), self.g.heart_rates(t))
        if not r.get("resting_hr"):
            return {"recorded": False}
        avg = r.get("seven_day_avg")
        res = {"today": r["resting_hr"], "seven_day_avg": avg}
        if avg:
            res["label"] = label(r["resting_hr"], avg - 3, avg + 3)
        return res

    def _readiness_bb(self, t: date) -> dict:
        raw = self.g.body_battery(t - timedelta(7), t) or []
        days = [(_g_date(x), gn.body_battery_day(x)) for x in raw]
        today = next((b for d, b in days if d == t.isoformat()), None)
        if not today or today.get("high") is None:
            return {"recorded": False}
        prior = [b["high"] for d, b in days if d != t.isoformat() and b.get("high") is not None]
        res = {"high_today": today["high"], "now": today.get("latest"), "charged_overnight": today.get("charged")}
        if prior:
            b = mean(prior)
            res.update(baseline_high=round(b), label=label(today["high"], b * 0.9, b * 1.1))
        return res

    def _readiness_load(self, t: date) -> dict:
        y = t - timedelta(1)
        acts = [gn.activity_summary(a) for a in self.g.activities(t - timedelta(28), y)]
        by_day: dict[str, float] = {}
        for a in acts:
            by_day[a["date"]] = by_day.get(a["date"], 0) + (a["_load"] or 0)
        y_load = round(by_day.get(y.isoformat(), 0))
        avg = sum(by_day.values()) / 28
        return {"load": y_load, "sessions": [a["name"] for a in acts if a["date"] == y.isoformat()],
                "daily_avg_28d": round(avg), "label": label(y_load, avg * 0.7, avg * 1.3) if avg else None,
                "source": "Garmin training load (EPOC)"}


def _g_date(x) -> str | None:
    return x.get("date") if isinstance(x, dict) else None

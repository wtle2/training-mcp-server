"""Dates in the athlete's local timezone (America/Chicago by default)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from common.config import TZ


def today() -> date:
    return datetime.now(TZ).date()


def parse_date(value: str | date | None, default: date | None = None) -> date:
    """Accept 'YYYY-MM-DD', 'today', 'yesterday', or a date."""
    if value is None or value == "":
        if default is None:
            raise ValueError("a date is required (YYYY-MM-DD)")
        return default
    if isinstance(value, date):
        return value
    v = value.strip().lower()
    if v == "today":
        return today()
    if v == "yesterday":
        return today() - timedelta(days=1)
    try:
        return date.fromisoformat(v[:10])
    except ValueError as exc:
        raise ValueError(f"bad date {value!r}; use YYYY-MM-DD") from exc


def day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=TZ)


def range_epochs(start: date, end: date) -> tuple[int, int]:
    """Epoch seconds covering start 00:00 through the end of `end`, local time."""
    return int(day_start(start).timestamp()), int(day_start(end + timedelta(days=1)).timestamp())


def date_range(start: date, end: date) -> list[date]:
    if end < start:
        start, end = end, start
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def to_local(dt_value: str | datetime | None) -> datetime | None:
    """Parse an ISO timestamp (UTC 'Z' or offset) and convert to local time."""
    if dt_value is None:
        return None
    if isinstance(dt_value, str):
        s = dt_value.replace("Z", "+00:00")
        dt_value = datetime.fromisoformat(s)
    if dt_value.tzinfo is None:
        return dt_value.replace(tzinfo=TZ)
    return dt_value.astimezone(TZ)


def is_settled(d: date, days: int = 2) -> bool:
    """True when a day is old enough that its data should no longer change."""
    return d < today() - timedelta(days=days - 1)


def week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())

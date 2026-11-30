import pytest

from cache import Cache, RateLedger, RateLimitExceeded


def test_cache_expiry(monkeypatch):
    c = Cache(":memory:")
    c.set("a", {"x": 1}, ttl=60)
    assert c.get("a") == {"x": 1}
    c.set("b", [1], ttl=-1)
    assert c.get("b") is None


def test_get_or_fetch_only_fetches_once():
    c = Cache(":memory:")
    calls = []
    fetch = lambda: calls.append(1) or {"v": 2}
    assert c.get_or_fetch("k", 60, fetch) == {"v": 2}
    assert c.get_or_fetch("k", 60, fetch) == {"v": 2}
    assert len(calls) == 1


def test_ledger_blocks_at_budget():
    clock = [1_800_000_000.0]
    ledger = RateLedger(Cache(":memory:"), per_15min=3, per_day=10, clock=lambda: clock[0])
    for _ in range(3):
        ledger.check()
        ledger.record()
    with pytest.raises(RateLimitExceeded, match="15-minute"):
        ledger.check()
    clock[0] += 15 * 60  # next window
    ledger.check()


def test_ledger_trusts_strava_headers():
    clock = [1_800_000_000.0]
    ledger = RateLedger(Cache(":memory:"), clock=lambda: clock[0])
    ledger.record({"x-readratelimit-usage": "96,400"})
    with pytest.raises(RateLimitExceeded):
        ledger.check()

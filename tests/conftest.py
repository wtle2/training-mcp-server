import json
import time

import httpx
import pytest

from cache import Cache
from strava.auth import TokenStore
from strava.client import StravaClient


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("STRAVA_CLIENT_ID", "1")
    monkeypatch.setenv("STRAVA_CLIENT_SECRET", "s")
    from common import config
    monkeypatch.setattr(config, "ZONES_PATH", tmp_path / "zones.json")
    monkeypatch.setattr(config, "STRAVA_TOKEN_PATH", tmp_path / "strava_tokens.json")


@pytest.fixture
def token_file(tmp_path):
    p = tmp_path / "strava_tokens.json"
    p.write_text(json.dumps({"access_token": "A", "refresh_token": "R",
                             "expires_at": time.time() + 3600}))
    return p


@pytest.fixture
def strava(token_file):
    http = httpx.Client()
    return StravaClient(Cache(":memory:"), TokenStore(token_file, http), http, sleep=lambda s: None)


RUN = {
    "id": 111, "name": "Easy run", "sport_type": "Run", "start_date": "2026-11-24T12:00:00Z",
    "moving_time": 3000, "elapsed_time": 3100, "distance": 8046.72, "total_elevation_gain": 30.0,
    "has_heartrate": True, "average_heartrate": 148.4, "max_heartrate": 162,
    "average_speed": 2.68224, "device_watts": False,
    "laps": [{"lap_index": 1, "moving_time": 3000, "distance": 8046.72, "average_speed": 2.68224,
              "average_heartrate": 148.4, "max_heartrate": 162}],
    "splits_standard": [{"split": 1, "moving_time": 600, "distance": 1609.344,
                         "average_speed": 2.68224, "average_heartrate": 145}],
}
SWIM = {
    "id": 222, "name": "Pool", "sport_type": "Swim", "start_date": "2026-11-25T11:30:00Z",
    "moving_time": 2700, "elapsed_time": 3300, "distance": 2743.2, "total_elevation_gain": 0,
    "has_heartrate": False, "average_speed": 1.016,
}
RIDE = {
    "id": 333, "name": "Trainer", "sport_type": "VirtualRide", "start_date": "2026-11-26T23:00:00Z",
    "moving_time": 3600, "elapsed_time": 3600, "distance": 32186.88, "total_elevation_gain": 100,
    "has_heartrate": True, "average_heartrate": 135, "max_heartrate": 150,
    "average_speed": 8.9408, "average_watts": 180, "weighted_average_watts": 190, "device_watts": True,
}


def hr_streams(n: int, hr: float, step: int = 1) -> dict:
    return {"time": {"data": list(range(0, n * step, step))},
            "heartrate": {"data": [hr] * n}}

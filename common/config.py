"""Paths and settings. Everything is resolved from the project folder, not the cwd,
because Claude desktop starts the server from its own working directory."""

from __future__ import annotations

import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_DIR / ".env")

DATA_DIR = Path(os.getenv("TRAINING_DATA_DIR", PROJECT_DIR / "data"))
CACHE_PATH = DATA_DIR / "cache.sqlite3"
STRAVA_TOKEN_PATH = DATA_DIR / "strava_tokens.json"
ZONES_PATH = DATA_DIR / "zones.json"

TZ_NAME = os.getenv("TRAINING_TZ", "America/Chicago")
TZ = ZoneInfo(TZ_NAME)

GARMIN_TOKEN_DIR = os.path.normpath(os.path.expanduser(os.getenv("GARMIN_TOKEN_DIR", "~/.garminconnect")))

STRAVA_REDIRECT_PORT = int(os.getenv("STRAVA_REDIRECT_PORT", "8722"))

# Optional: the race you're training for, shown to Claude in the server instructions
RACE_NAME = os.getenv("RACE_NAME", "").strip()
RACE_DATE = os.getenv("RACE_DATE", "").strip()
RACE_GOAL = os.getenv("RACE_GOAL", "").strip()


def race_line() -> str:
    if not RACE_NAME:
        return "Training data for one athlete."
    line = f"Training data for one athlete preparing for {RACE_NAME}"
    if RACE_DATE:
        line += f" on {RACE_DATE}"
    if RACE_GOAL:
        line += f" (goal: {RACE_GOAL})"
    return line + "."


def strava_credentials() -> tuple[str | None, str | None]:
    return os.getenv("STRAVA_CLIENT_ID"), os.getenv("STRAVA_CLIENT_SECRET")


def ensure_data_dir() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR

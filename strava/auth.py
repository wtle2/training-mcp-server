"""Strava OAuth tokens: stored in data/strava_tokens.json, refreshed automatically."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx

from common import config

TOKEN_URL = "https://www.strava.com/oauth/token"
AUTHORIZE_URL = "https://www.strava.com/oauth/authorize"
SCOPES = "read,activity:read_all,profile:read_all"
REAUTH_HINT = "Run `uv run auth_strava.py` in the project folder to connect Strava again."


class StravaAuthError(Exception):
    """Strava credentials or tokens are missing, revoked, or rejected."""


class TokenStore:
    def __init__(self, path: Path | None = None, http: httpx.Client | None = None):
        self.path = Path(path or config.STRAVA_TOKEN_PATH)
        self.http = http or httpx.Client(timeout=20)

    def load(self) -> dict:
        if not self.path.exists():
            raise StravaAuthError(f"No Strava tokens found. {REAUTH_HINT}")
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StravaAuthError(f"Strava token file is unreadable. {REAUTH_HINT}") from exc

    def save(self, tokens: dict) -> None:
        keep = {k: tokens[k] for k in ("access_token", "refresh_token", "expires_at") if k in tokens}
        if "athlete" in tokens and isinstance(tokens["athlete"], dict):
            keep["athlete_id"] = tokens["athlete"].get("id")
        else:
            old = self.load() if self.path.exists() else {}
            if old.get("athlete_id"):
                keep["athlete_id"] = old["athlete_id"]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(keep), encoding="utf-8")
        os.replace(tmp, self.path)

    def access_token(self) -> str:
        tokens = self.load()
        if tokens.get("expires_at", 0) - 300 > time.time():
            return tokens["access_token"]
        return self.refresh(tokens)["access_token"]

    def refresh(self, tokens: dict | None = None) -> dict:
        tokens = tokens or self.load()
        client_id, client_secret = config.strava_credentials()
        if not client_id or not client_secret:
            raise StravaAuthError("STRAVA_CLIENT_ID / STRAVA_CLIENT_SECRET are missing from .env.")
        try:
            resp = self.http.post(TOKEN_URL, data={
                "client_id": client_id, "client_secret": client_secret,
                "grant_type": "refresh_token", "refresh_token": tokens.get("refresh_token", ""),
            })
        except httpx.HTTPError as exc:
            raise StravaAuthError(f"Could not reach Strava to refresh the token ({exc}).") from exc
        if resp.status_code in (400, 401, 403):
            raise StravaAuthError(f"Strava rejected the refresh token (HTTP {resp.status_code}). {REAUTH_HINT}")
        resp.raise_for_status()
        new = resp.json()
        self.save(new)  # Strava may rotate the refresh token; always keep the newest
        return new

    def exchange_code(self, code: str) -> dict:
        client_id, client_secret = config.strava_credentials()
        resp = self.http.post(TOKEN_URL, data={
            "client_id": client_id, "client_secret": client_secret,
            "code": code, "grant_type": "authorization_code",
        })
        if resp.status_code >= 400:
            raise StravaAuthError(f"Code exchange failed: HTTP {resp.status_code} {resp.text[:200]}")
        tokens = resp.json()
        self.save(tokens)
        return tokens

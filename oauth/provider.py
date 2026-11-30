"""Single-user OAuth 2.1 authorization server for the remote connector.

Flow: Claude registers itself (dynamic client registration), sends the browser to
/authorize, we redirect to our /login page, the passphrase is checked, and we redirect back
to Claude with a one-time code. Claude swaps the code (with PKCE) for tokens.

Every secret value (codes, access and refresh tokens) is stored only as a SHA-256 hash.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
                                      RefreshToken, RegistrationError, TokenError, construct_redirect_uri)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

ALLOWED_REDIRECTS = {
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
}
SUBJECT = "owner"
PENDING_TTL = 10 * 60
CODE_TTL = 5 * 60
ACCESS_TTL = 60 * 60
REFRESH_TTL = 30 * 24 * 3600
MAX_FAILURES = 5
LOCKOUT_S = 15 * 60


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class LoginLocked(Exception):
    pass


class TrainingOAuthProvider:
    def __init__(self, db_path: Path | str, resource_url: str, verify_passphrase,
                 allowed_redirects: set[str] | None = None, clock=time.time):
        self.resource_url = resource_url
        self._verify = verify_passphrase
        self.allowed_redirects = allowed_redirects or ALLOWED_REDIRECTS
        self.clock = clock
        if str(db_path) != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        for table in ("clients", "pending", "codes", "access", "refresh"):
            self.db.execute(f"CREATE TABLE IF NOT EXISTS {table} (k TEXT PRIMARY KEY, v TEXT NOT NULL,"
                            " expires REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS failures (ts REAL NOT NULL)")
        self.db.commit()

    # -- tiny storage helpers ----------------------------------------------------------
    def _put(self, table: str, key: str, value: dict, ttl: float | None) -> None:
        with self._lock:
            self.db.execute(f"INSERT OR REPLACE INTO {table} (k, v, expires) VALUES (?, ?, ?)",
                            (key, json.dumps(value), None if ttl is None else self.clock() + ttl))
            self.db.commit()

    def _get(self, table: str, key: str) -> dict | None:
        with self._lock:
            row = self.db.execute(f"SELECT v, expires FROM {table} WHERE k = ?", (key,)).fetchone()
        if not row:
            return None
        if row[1] is not None and row[1] < self.clock():
            self._del(table, key)
            return None
        return json.loads(row[0])

    def _del(self, table: str, key: str) -> None:
        with self._lock:
            self.db.execute(f"DELETE FROM {table} WHERE k = ?", (key,))
            self.db.commit()

    # -- clients ---------------------------------------------------------------------------
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        data = self._get("clients", client_id)
        return OAuthClientInformationFull.model_validate(data) if data else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        if not uris or any(u not in self.allowed_redirects for u in uris):
            raise RegistrationError("invalid_redirect_uri",
                                    "This server only accepts Claude's connector callback.")
        self._put("clients", client_info.client_id, client_info.model_dump(mode="json"), None)

    # -- authorize + login -------------------------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if str(params.redirect_uri) not in self.allowed_redirects:
            raise AuthorizeError("invalid_request", "redirect_uri not allowed")
        req_id = secrets.token_urlsafe(32)
        self._put("pending", _h(req_id), {
            "client_id": client.client_id,
            "client_name": client.client_name,
            "params": params.model_dump(mode="json"),
        }, PENDING_TTL)
        return f"{self.issuer_base}/login?req={req_id}"

    issuer_base = ""  # set by remote.py to the public URL

    def pending(self, req_id: str) -> dict | None:
        return self._get("pending", _h(req_id)) if req_id else None

    def locked_for(self) -> int:
        """Seconds left on the lockout, or 0."""
        since = self.clock() - LOCKOUT_S
        with self._lock:
            rows = self.db.execute("SELECT ts FROM failures WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
        if len(rows) < MAX_FAILURES:
            return 0
        return int(rows[-MAX_FAILURES][0] + LOCKOUT_S - self.clock()) + 1

    def complete_login(self, req_id: str, passphrase: str) -> str:
        """Check the passphrase; on success return the redirect URL back to Claude."""
        if self.locked_for():
            raise LoginLocked()
        req = self.pending(req_id)
        if req is None:
            raise AuthorizeError("invalid_request", "This sign-in link expired. Start again from Claude.")
        if not self._verify(passphrase):
            with self._lock:
                self.db.execute("INSERT INTO failures (ts) VALUES (?)", (self.clock(),))
                self.db.execute("DELETE FROM failures WHERE ts < ?", (self.clock() - 2 * LOCKOUT_S,))
                self.db.commit()
            if self.locked_for():
                raise LoginLocked()
            raise PermissionError("wrong passphrase")
        with self._lock:
            self.db.execute("DELETE FROM failures")
            self.db.commit()
        self._del("pending", _h(req_id))
        p = req["params"]
        code = secrets.token_urlsafe(32)
        self._put("codes", _h(code), {
            "client_id": req["client_id"], "scopes": p.get("scopes") or [],
            "code_challenge": p["code_challenge"], "redirect_uri": p["redirect_uri"],
            "redirect_uri_provided_explicitly": p["redirect_uri_provided_explicitly"],
            "resource": p.get("resource"), "expires_at": self.clock() + CODE_TTL,
        }, CODE_TTL)
        return construct_redirect_uri(p["redirect_uri"], code=code, state=p.get("state"))

    # -- codes and tokens ----------------------------------------------------------------------
    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AuthorizationCode | None:
        data = self._get("codes", _h(authorization_code))
        if not data or data["client_id"] != client.client_id:
            return None
        return AuthorizationCode(code=authorization_code, subject=SUBJECT, **data)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        if self._get("codes", _h(authorization_code.code)) is None:
            raise TokenError("invalid_grant", "code already used")
        self._del("codes", _h(authorization_code.code))
        return self._issue(client.client_id, authorization_code.scopes)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        data = self._get("refresh", _h(refresh_token))
        if not data or data["client_id"] != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=data["client_id"], scopes=data["scopes"],
                            expires_at=int(data["expires_at"]), resource=self.resource_url, subject=SUBJECT)

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        old = self._get("refresh", _h(refresh_token.token))
        if old is None:
            raise TokenError("invalid_grant", "refresh token already used or revoked")
        self._del("refresh", _h(refresh_token.token))
        self._del("access", old["access_hash"])
        return self._issue(client.client_id, scopes or refresh_token.scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        data = self._get("access", _h(token))
        if not data:
            return None
        return AccessToken(token=token, client_id=data["client_id"], scopes=data["scopes"],
                           expires_at=int(data["expires_at"]), resource=self.resource_url, subject=SUBJECT)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        for table in ("access", "refresh"):
            data = self._get(table, _h(token.token))
            if data:
                self._del(table, _h(token.token))
                self._del("refresh" if table == "access" else "access", data["pair_hash"])

    def _issue(self, client_id: str, scopes: list[str]) -> OAuthToken:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        now = self.clock()
        self._put("access", _h(access), {"client_id": client_id, "scopes": scopes,
                                         "expires_at": now + ACCESS_TTL, "pair_hash": _h(refresh)}, ACCESS_TTL)
        self._put("refresh", _h(refresh), {"client_id": client_id, "scopes": scopes,
                                           "expires_at": now + REFRESH_TTL, "access_hash": _h(access),
                                           "pair_hash": _h(access)}, REFRESH_TTL)
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL,
                          refresh_token=refresh, scope=" ".join(scopes) or None)

    async def exchange_identity_assertion(self, client, params) -> OAuthToken:
        raise TokenError("unsupported_grant_type", "not supported")

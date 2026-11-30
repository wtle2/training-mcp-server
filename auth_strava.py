"""One-time Strava connection.

1. Put STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET in .env
2. Run:  uv run auth_strava.py
3. Approve access in the browser window that opens.

The refresh token is saved to data/strava_tokens.json; the server refreshes access tokens itself.
"""

from __future__ import annotations

import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from common import config
from strava.auth import AUTHORIZE_URL, SCOPES, StravaAuthError, TokenStore

REQUIRED = {"read", "activity:read_all", "profile:read_all"}


def main() -> int:
    client_id, client_secret = config.strava_credentials()
    if not client_id or not client_secret or "paste" in (client_secret or ""):
        print("STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET must be set in .env first (see .env.example).")
        return 1

    port = config.STRAVA_REDIRECT_PORT
    redirect = f"http://localhost:{port}/callback"
    state = secrets.token_urlsafe(16)
    result: dict = {}
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = parse_qs(urlparse(self.path).query)
            if urlparse(self.path).path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            if q.get("state", [""])[0] != state:
                result["error"] = "state mismatch (possible stale browser tab); run the script again"
            elif "error" in q:
                result["error"] = q["error"][0]
            else:
                result["code"] = q.get("code", [""])[0]
                result["scope"] = q.get("scope", [""])[0]
            ok = "code" in result
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Strava connected. You can close this tab." if ok else f"Strava auth failed: {result.get('error')}"
            self.wfile.write(f"<html><body style='font-family:sans-serif'><h2>{msg}</h2></body></html>".encode())
            done.set()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    url = AUTHORIZE_URL + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code",
        "approval_prompt": "force", "scope": SCOPES, "state": state,
    })
    print("Opening Strava in your browser. If it does not open, paste this URL:\n\n" + url + "\n")
    webbrowser.open(url)
    print("Waiting for you to click Authorize (5 minute limit)...")
    if not done.wait(300):
        server.shutdown()
        print("Timed out waiting for Strava.")
        return 1
    server.shutdown()

    if "code" not in result:
        print(f"Authorization failed: {result.get('error')}")
        return 1
    granted = set(result.get("scope", "").split(","))
    missing = REQUIRED - granted
    if missing:
        print(f"Warning: these permissions were not granted: {', '.join(sorted(missing))}. "
              "Leave every box ticked on the Strava page. Run the script again to fix it.")
    try:
        tokens = TokenStore().exchange_code(result["code"])
    except StravaAuthError as exc:
        print(exc)
        return 1
    athlete = tokens.get("athlete") or {}
    print(f"Connected as {athlete.get('firstname', '')} {athlete.get('lastname', '')}".strip()
          + f". Tokens saved to {config.STRAVA_TOKEN_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Remote (HTTPS) version of the training server, for claude.ai custom connectors.

Runs on this PC at 127.0.0.1:REMOTE_PORT; Tailscale Funnel publishes it at PUBLIC_URL.
Every MCP request needs an OAuth token; the only way to get one is the passphrase page.

Run:  uv run remote.py
"""

from __future__ import annotations

import logging
import os
import sys
from urllib.parse import urlparse

from mcp.server.auth.provider import AuthorizeError
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

import server
from common import config
from oauth import login_page
from oauth.passphrase import verify_passphrase
from oauth.provider import LoginLocked, TrainingOAuthProvider

logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("remote")

SECURITY_HEADERS = {"Content-Security-Policy": login_page.CSP, "X-Frame-Options": "DENY",
                    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def build_app(public_url: str, passphrase_hash: str, db_path=None, allowed_redirects=None):
    public_url = public_url.rstrip("/")
    host = urlparse(public_url).netloc
    resource_url = f"{public_url}/mcp"
    provider = TrainingOAuthProvider(db_path or (config.DATA_DIR / "oauth.sqlite3"), resource_url,
                                     lambda p: verify_passphrase(p.strip(), passphrase_hash), allowed_redirects)
    provider.issuer_base = public_url

    mcp = MCPServer(
        "training", instructions=server.INSTRUCTIONS, auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=public_url, resource_server_url=resource_url, validate_token_resource=True,
            client_registration_options=ClientRegistrationOptions(enabled=True),
            revocation_options=RevocationOptions(enabled=True),
        ),
    )
    for fn in server.TOOLS:
        mcp.add_tool(fn)

    @mcp.custom_route("/login", methods=["GET", "POST"])
    async def login(request: Request) -> Response:
        if request.method == "GET":
            req_id = request.query_params.get("req", "")
            req = provider.pending(req_id)
            if req is None:
                return _page("", None, "This sign-in link expired. Start again from Claude.", True, 400)
            if provider.locked_for():
                return _page(req_id, req.get("client_name"), _locked_msg(provider), True, 429)
            return _page(req_id, req.get("client_name"))
        form = await request.form()
        req_id, passphrase = str(form.get("req", "")), str(form.get("passphrase", ""))
        req = provider.pending(req_id)
        try:
            url = provider.complete_login(req_id, passphrase)
        except LoginLocked:
            log.warning("login locked after repeated failures")
            return _page(req_id, req and req.get("client_name"), _locked_msg(provider), True, 429)
        except PermissionError:
            log.warning("wrong passphrase")
            return _page(req_id, req and req.get("client_name"), "Wrong passphrase.", False, 401)
        except AuthorizeError as exc:
            return _page("", None, exc.error_description or "Sign-in failed.", True, 400)
        log.info("login ok; redirecting back to Claude")
        return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request: Request) -> Response:
        return JSONResponse({"ok": True})

    app = mcp.streamable_http_app(
        stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[host, "127.0.0.1:*", "localhost:*"],
            allowed_origins=["https://claude.ai", "https://claude.com", public_url,
                             "http://127.0.0.1:*", "http://localhost:*"],
        ),
    )
    return app, provider


def _locked_msg(provider) -> str:
    return f"Too many wrong tries. Try again in {provider.locked_for() // 60 + 1} minutes."


def _page(req_id, client_name, error=None, disabled=False, status=200) -> HTMLResponse:
    return HTMLResponse(login_page.render(req_id, client_name, error, disabled), status_code=status,
                        headers=SECURITY_HEADERS)


def main() -> int:
    public_url = os.getenv("PUBLIC_URL", "").strip()
    pw_hash = os.getenv("REMOTE_PASSPHRASE_HASH", "").strip()
    port = int(os.getenv("REMOTE_PORT", "8765"))
    if not public_url.startswith("https://"):
        print("Set PUBLIC_URL in .env to your Funnel address, e.g. https://my-pc.tail1234.ts.net")
        return 1
    if not pw_hash:
        print("No passphrase set. Run:  uv run set_passphrase.py")
        return 1
    config.ensure_data_dir()
    from logging.handlers import RotatingFileHandler
    fh = RotatingFileHandler(config.DATA_DIR / "remote.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(fh)
    app, _ = build_app(public_url, pw_hash)
    import uvicorn
    log.info("serving %s/mcp (local 127.0.0.1:%d)", public_url.rstrip("/"), port)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", proxy_headers=True,
                forwarded_allow_ips="127.0.0.1")
    return 0


if __name__ == "__main__":
    sys.exit(main())

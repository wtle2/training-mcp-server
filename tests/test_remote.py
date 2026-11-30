import base64
import hashlib
import re
import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from oauth.passphrase import hash_passphrase, verify_passphrase
from remote import build_app

PUBLIC = "https://pc.example.ts.net"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
PASS = "correct horse battery staple"
HASH = hash_passphrase(PASS)


@pytest.fixture
def client(tmp_path):
    app, _ = build_app(PUBLIC, HASH, db_path=tmp_path / "oauth.sqlite3")
    with TestClient(app, base_url=PUBLIC, follow_redirects=False) as c:
        yield c


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def register(c, redirect=CALLBACK):
    return c.post("/register", json={"redirect_uris": [redirect], "client_name": "Claude",
                                     "token_endpoint_auth_method": "none",
                                     "grant_types": ["authorization_code", "refresh_token"],
                                     "response_types": ["code"]})


def start_login(c):
    client_id = register(c).json()["client_id"]
    verifier, challenge = pkce()
    r = c.get("/authorize", params={"response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK,
                                    "code_challenge": challenge, "code_challenge_method": "S256",
                                    "state": "st8", "resource": f"{PUBLIC}/mcp"})
    assert r.status_code == 302, r.text
    login_url = r.headers["location"]
    assert login_url.startswith(f"{PUBLIC}/login?req=")
    req_id = parse_qs(urlparse(login_url).query)["req"][0]
    return client_id, verifier, req_id


def full_login(c):
    client_id, verifier, req_id = start_login(c)
    r = c.post("/login", data={"req": req_id, "passphrase": PASS})
    assert r.status_code == 302
    back = urlparse(r.headers["location"])
    assert f"{back.scheme}://{back.netloc}{back.path}" == CALLBACK
    q = parse_qs(back.query)
    assert q["state"] == ["st8"]
    tok = c.post("/token", data={"grant_type": "authorization_code", "code": q["code"][0], "client_id": client_id,
                                 "redirect_uri": CALLBACK, "code_verifier": verifier,
                                 "resource": f"{PUBLIC}/mcp"})
    assert tok.status_code == 200, tok.text
    return client_id, tok.json()


def mcp_call(c, token, method, params=None, id_=1):
    return c.post("/mcp", headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                                   "MCP-Protocol-Version": "2025-06-18"},
                  json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})


def init(c, token):
    return mcp_call(c, token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                             "clientInfo": {"name": "test", "version": "1"}})


def test_passphrase_hashing():
    assert verify_passphrase(PASS, HASH)
    assert not verify_passphrase("nope", HASH)
    assert not verify_passphrase(PASS, "garbage")
    assert PASS not in HASH


def test_mcp_requires_token(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401
    assert "resource_metadata" in r.headers.get("www-authenticate", "")
    assert init(client, "made-up-token").status_code == 401


def test_discovery_metadata(client):
    pr = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert pr["resource"] == f"{PUBLIC}/mcp" and pr["authorization_servers"][0].rstrip("/") == PUBLIC
    asm = client.get("/.well-known/oauth-authorization-server").json()
    assert asm["registration_endpoint"] == f"{PUBLIC}/register"
    assert "S256" in asm["code_challenge_methods_supported"]


def test_register_rejects_other_redirects(client):
    assert register(client, "https://evil.example/cb").status_code == 400


def test_full_flow_then_tools(client):
    _, tokens = full_login(client)
    assert tokens["token_type"].lower() == "bearer" and tokens["refresh_token"]
    r = init(client, tokens["access_token"])
    assert r.status_code == 200, r.text
    listed = mcp_call(client, tokens["access_token"], "tools/list", id_=2)
    names = {t["name"] for t in listed.json()["result"]["tools"]}
    assert len(names) == 12 and "readiness_today" in names
    zones = mcp_call(client, tokens["access_token"], "tools/call", {"name": "set_zones",
                                                                    "arguments": {"max_hr": 190}}, id_=3)
    assert '"max_hr":190' in zones.json()["result"]["content"][0]["text"]


def test_wrong_passphrase_then_lockout(client):
    _, _, req_id = start_login(client)
    r = client.post("/login", data={"req": req_id, "passphrase": "wrong"})
    assert r.status_code == 401 and "Wrong passphrase" in r.text
    for _ in range(4):
        r = client.post("/login", data={"req": req_id, "passphrase": "wrong"})
    assert r.status_code == 429 and "Too many" in r.text
    r = client.post("/login", data={"req": req_id, "passphrase": PASS})   # even the right one waits
    assert r.status_code == 429


def test_code_is_single_use_and_refresh_rotates(client):
    client_id, tokens = full_login(client)
    data = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": client_id}
    new = client.post("/token", data=data)
    assert new.status_code == 200
    assert client.post("/token", data=data).status_code == 400            # old refresh token is dead
    assert init(client, tokens["access_token"]).status_code == 401         # old access token too
    assert init(client, new.json()["access_token"]).status_code == 200


def test_pasted_passphrase_with_whitespace_works(client):
    _, _, req_id = start_login(client)
    r = client.post("/login", data={"req": req_id, "passphrase": f"  {PASS}\r\n"})
    assert r.status_code == 302


def test_generated_passphrase_format():
    from set_passphrase import generate
    p = generate()
    assert re.fullmatch(r"([a-z2-9]{5}-){3}[a-z2-9]{5}", p) and generate() != p


def test_expired_login_link(client):
    r = client.get("/login", params={"req": "not-a-real-request"})
    assert r.status_code == 400 and "expired" in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_login_page_escapes_html(client):
    from oauth.login_page import render
    assert "<script>" not in render('"><script>', "<script>alert(1)</script>")

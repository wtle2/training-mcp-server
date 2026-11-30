# Remote connector (home PC + Tailscale Funnel) — design

## Intent
Use the training tools from claude.ai (phone included) as a custom connector, so they can
be wired into the coach. Free: the server runs on the home PC and Tailscale Funnel gives it
a fixed public HTTPS address. Garmin keeps seeing a home IP, so it's less likely to block it.

## Goals
- Same 12 tools as the local server, reachable at `https://<pc>.<tailnet>.ts.net/mcp`.
- claude.ai adds it with no extra settings: OAuth 2.1 with dynamic client registration.
- One sign-in per device: a passphrase page. After that, tokens refresh silently.
- Local stdio use in Claude Code and the desktop app keeps working unchanged.

## Non-goals / anti-goals
- No cloud hosting, no paid services, no custom domain.
- Never reachable without a valid token. No secret-URL-only access.
- The passphrase is never stored in plain text, and neither are tokens.

## Approaches (picked: C)
- A. Strava connector + athletedata: nothing to build, but it's a paid third party and not your tools.
- B. Fly.io: always on, ~$2–5/mo; Garmin is more likely to block data-center IPs.
- **C. Home PC + tunnel (chosen):** free; only up while the PC is on and awake.
  Tunnel: **Tailscale Funnel**, picked over Cloudflare quick tunnels (the URL changes on every
  restart) and ngrok free (bandwidth cap, plus a browser warning page that breaks sign-in).
  Sign-in: **passphrase page**, picked over GitHub OAuth (more setup).
- D. Cloudflare Workers: can't run the Garmin library. Rejected.

## Design
- `remote.py`: imports the existing tools from `server.py` and serves them over streamable
  HTTP on `127.0.0.1:8765`, with `AuthSettings(issuer_url=PUBLIC_URL, DCR on, revocation on)`.
- `oauth/provider.py`: the SDK's `OAuthAuthorizationServerProvider`, backed by SQLite
  (`data/oauth.sqlite3`). Clients, auth codes (5 min), access tokens (1 h) and refresh tokens
  (30 d) are stored as SHA-256 hashes. PKCE is enforced by the SDK.
- Registration accepts only Claude's callbacks (`https://claude.ai/api/mcp/auth_callback`,
  `https://claude.com/api/mcp/auth_callback`). Anything else is rejected.
- `/login` page: `authorize()` sends the browser to a one-time login request. The form posts
  the passphrase, which is checked against a scrypt hash in `.env` (`REMOTE_PASSPHRASE_HASH`).
  5 wrong tries lock it for 15 minutes. On success it redirects to Claude with the code.
- `set_passphrase.py`: prompts twice (hidden) and writes the hash to `.env`.
- `.env`: `PUBLIC_URL`, `REMOTE_PORT`, `REMOTE_PASSPHRASE_HASH`.
- Auto-start: a Windows Task Scheduler task at logon runs `uv run remote.py`. Funnel runs in
  the background (`tailscale funnel --bg 8765`) and survives reboots.

## Your steps (can't be automated)
Install Tailscale and sign in, approve Funnel/HTTPS in the Tailscale admin page, pick the
passphrase, then on claude.ai: Settings → Connectors → Add custom connector → paste the URL
→ Connect → enter the passphrase.

## Risks
- Funnel makes the server public on the internet. Everything except the OAuth endpoints
  requires a token.
- If the PC sleeps or is off, the connector fails until it's back. Changing the sleep setting
  is left to you.
- Funnel has had version-specific breakages; pin or update if the URL stops working.

## Tests
Full OAuth flow against the app in-process (register → authorize → login → token →
`/mcp` call), wrong passphrase, lockout, a disallowed redirect URI, `/mcp` without a token →
401, and refresh-token rotation.

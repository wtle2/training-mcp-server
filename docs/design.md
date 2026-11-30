# Training MCP Server — design (approved 2026-11-30)

## Intent
A personal, local MCP server (stdio) that lets Claude read my training data while I train
for IRONMAN 70.3 Texas (April 4, 2027, goal sub-5:00). Used from Claude Code and the Claude
desktop app. Single user, single machine.

## Goals
- Workouts from Garmin Connect; Strava (official API) as the fallback. (Originally Strava-first;
  switched 2026-11-30 at the user's request.)
- Sleep, HRV, resting HR, Body Battery, stress, training status, readiness from Garmin.
- Local training zones + "did this session hit its target" checks.
- Compact JSON, America/Chicago dates, graceful handling of missing data.

## Non-goals / anti-goals
- No writing to Strava or Garmin. No remote hosting (explained in README only).
- Never store the Garmin password. No secrets in code or in git.
- Never crash a tool on auth or rate-limit problems: return a clear message instead.

## Constraints and decisions
- Python 3.12+, uv, official MCP Python SDK 2.x (`MCPServer`, the renamed FastMCP), stdio.
- Strava via plain `httpx`. Rate limits: 100 req / 15 min, 1,000 / day (stay under 95 / 950),
  tracked in SQLite and from `X-ReadRateLimit-*` headers; retries with backoff on 5xx/network.
- Garmin via `garminconnect` 0.3.x pinned. **garth is deprecated** (Mar 2026); 0.3.x logs in
  itself and saves `~/.garminconnect/garmin_tokens.json`. This replaces the "garth tokens" part
  of the original request.
- Secrets: `.env` (Strava client id/secret). Tokens, cache, zones live in `data/` (gitignored),
  resolved relative to the project, not the cwd.
- Cache TTLs: finished days are long-lived (activities 30 d, recovery 7 d); today/recent data
  short (activities 15 min, recovery 30 min).
- Units: run/bike/other distance in miles, run pace min/mi, bike mph, swim yards + /100yd.
- HR zones (5): from `threshold_hr` if set (85/90/95/100 % LTHR), else `max_hr`
  (60/70/80/90 %), else Strava athlete zones. Time in zone from the HR stream.
- Workout ids: Strava ids are plain numbers; Garmin fallback ids are `garmin:<id>`.

## Approaches considered
1. **stravalib + garminconnect** — stravalib adds a model layer we don't need and hides
   rate-limit headers. Rejected.
2. **httpx for Strava + garminconnect for Garmin (chosen)** — small, explicit, easy to mock
   with respx; full control over rate limiting.
3. **Use the existing athletedata connector** — not what was asked; no apps connected.

## Layout
`server.py` (tools), `strava/` (client, auth, normalize), `garmin/` (client, normalize),
`cache/` (SQLite cache + rate-limit ledger), `common/` (config, units, time, zones),
`auth_strava.py`, `auth_garmin.py`, `scripts/smoke_test.py`, `tests/`, `README.md`.

## Left to the builder
Exact JSON field names, target-string grammar for `compare_to_target`, readiness thresholds
(stated in output so Claude can explain them).

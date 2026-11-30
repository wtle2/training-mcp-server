# Training MCP Server Implementation Plan

> Executed natively in-session (user said "start building"). Spec: `docs/design.md`.

**Goal:** stdio MCP server exposing Strava workouts, Garmin recovery data, and zone tools.
**Architecture:** thin `server.py` tool layer → `workouts.py` / `recovery.py` services → `strava/` and
`garmin/` clients, all sharing `cache/` (SQLite cache + Strava rate ledger) and `common/`.
**Tech Stack:** Python 3.12+, uv, mcp 2.x `MCPServer`, httpx, garminconnect 0.3.21, pytest, respx.

## Global Constraints
- No secrets in code or git; `.env`, `data/`, `.venv/` gitignored. Garmin password never stored.
- Strava budget: 95 req / 15 min, 950 / day (limits 100 / 1,000). Backoff on 5xx/network.
- All dates America/Chicago, `YYYY-MM-DD` (also accept `today`, `yesterday`).
- Tools return compact JSON strings; auth/rate errors become `{"error":..., "fix":...}`.
- Miles, min/mi, mph; swims in yards and min/100yd.

## Review Focus
1. Swim with no HR → zones/HR fields `null`, no crash (test in Task 3).
2. No sleep recorded for a night → `{"date":..., "recorded": false}` (Task 4).
3. Strava token expired/revoked → Garmin fallback with `strava_error` (Task 5).
4. Garmin tokens missing → message says run `uv run auth_garmin.py` (Task 4).
5. Strava 429 / local budget exhausted → no request sent, clear message (Task 2).

### Task 1: common + cache
Files: `common/{config,timeutil,units,zones}.py`, `cache/store.py`, `tests/test_common.py`, `tests/test_cache.py`.
Produces: `parse_date(s)->date`, `day_bounds(d)->(epoch,epoch)`, `meters_to_miles`, `pace_min_per_mile(mps)->"m:ss"`,
`swim_pace_per_100yd(mps)`, `build_hr_zones(zones_cfg, strava_zones)->list[(lo,hi)]`, `time_in_zones(times, hrs, zones)`,
`Cache.get/set(key, value, ttl)`, `RateLedger.check()/record(headers)`.
Tests: pace 4.4704 m/s → "6:00"; LTHR 160 → Z2 136–143; cache expiry; ledger blocks at 95.

### Task 2: Strava client + auth script
Files: `strava/{auth,client,normalize}.py`, `auth_strava.py`, `tests/test_strava.py`.
Produces: `StravaClient.list_activities(after, before)`, `.get_activity(id)`, `.get_streams(id, keys)`,
`.get_athlete_zones()`; `normalize_summary(act)`, `normalize_detail(act, streams, zones)`.
Tests (respx): token auto-refresh when `expires_at` past; 429 → `StravaRateLimited`; normalized run summary values.

### Task 3: workouts service
Files: `workouts.py`, `tests/test_workouts.py`. Produces `list_activities`, `get_activity`, `weekly_summary`,
`compare_to_target(activity_id, target)`. Tests: weekly totals per sport; swim w/o HR; target "easy run, HR under 155".

### Task 4: Garmin client + recovery + auth script
Files: `garmin/{client,normalize}.py`, `recovery.py`, `auth_garmin.py`, `tests/test_recovery.py`.
Tests (fake Garmin object): sleep normalize; missing sleep; HRV label vs baseline; readiness labels; missing tokens msg.

### Task 5: server + fallback + zones tools
Files: `server.py`, `tests/test_server.py`. Tests: every tool registered; Strava auth failure → Garmin fallback.

### Task 6: smoke test, README, registration
Files: `scripts/smoke_test.py`, `README.md`, `.env.example`, `.gitignore`. Verify: `uv run pytest` green;
server lists tools over stdio; `claude mcp add --scope user`.

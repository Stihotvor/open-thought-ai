# Decision: admin login (issue #36)

## Context
See `requirements.md`. Four design-path agents sketched four paths (2026-12-01). The user chose at G1: in-memory sessions, and the peer allowlist plus login.

## Options
| Row | 1 In-memory | 2 All Postgres | 3 Signed cookie | 4 Smallest code |
|---|---|---|---|---|
| Fit to constraints | All. C11 one worker holds. | Breaks E4 (login needs DB) and C7 (purge needs DELETE). | Adds a secret. Breaks E9 after restart. | Same as path 1. |
| Failure modes | Restart ends sessions, resets lockouts. DB down: audit goes to the log. | DB outage locks the owner out. | Logged-out cookie lives again after restart. | As path 1. |
| Complexity | 5 small modules, 1 table. | 2 tables, 5 services. | Codec, revocation set, secret check. | 3 modules, one grows large. |
| Effort | M | M | M | S-M |
| Main risk | Memory stores need a cap and sweep. | Owner lockout in an outage. | Secret leak forges admin sessions. | One big `auth.py`. |

## Decision
Verdict: path 1 with the module split of path 4 (the user chose it at G1). Reasons:
1. It meets E4 and C7 as written, and adds no new secret.
2. Restart resets are accepted by E5. One worker is already a rule.
3. Small modules keep each file easy to test (C13).

Given up: sessions that survive a restart, and lockouts that survive a restart. An attacker who can crash the process gets a fresh failure budget. Accepted on a LAN admin page.

Rules the build must follow:
1. Modules in `server/src/ota_server/web/`: `auth_password.py` (argon2id verify, hash, startup check), `auth_sessions.py` (SessionStore), `auth_throttle.py` (LoginThrottle), `auth_audit.py` (AuditWriter), `auth_deps.py` (`require_session`, `require_csrf`, `require_recent_auth`), `page_auth.py` (login, logout, reauth routes), templates `login.html` and `reauth.html`. CLI `web/admin_hash_cli.py`, script `ota-admin-hash`. New dependency: `argon2-cffi`.
2. Every store takes an injected clock and has a size cap and a sweep. A new `AuthState` object is created in `mount_web` and stored in `app.state`.
3. Config: `OTA_ADMIN_PASSWORD_HASH` and `OTA_WEB_COOKIE_SECURE` (bool, default false). With the web on and the hash missing or not argon2id, `mount_web` raises at startup. The error names the setting only.
4. Routes: a public router (guard only) holds GET and POST `/login`. A session router (guard, then `require_session`) holds all #35 pages, POST `/logout`, GET and POST `/reauth`. A route-list test fails if a web route lacks `admin_guard`, and fails if a route other than `/login` and `/static` lacks `require_session`.
5. Guard order: peer allowlist (404), session check (303 to `/login`, cookie cleared). Static files stay public with the allowlist only (CSS only).
6. Session: id `secrets.token_urlsafe(32)`, cookie `ota_session`, `HttpOnly`, `SameSite=Strict`, `Secure` per setting, `Path=/`. Idle 30 min, absolute 8 h. A new id on login and on re-auth (the old id is deleted). Store keeps `created`, `last_seen`, `reauth_at`, `csrf`.
7. CSRF: session routes use the per-session token in a hidden field, compared with `hmac.compare_digest`. The login form uses a double-submit cookie `ota_login_csrf` (random, `HttpOnly`, `SameSite=Strict`, new on each GET `/login`). All POST routes also check `Origin` (or `Referer` host when `Origin` is absent) against the `Host` header. Failure: 403 and an audit event.
8. Login order on POST: CSRF and Origin, then lockout read, then argon2 verify in the threadpool (always, a dummy hash when there is nothing to verify), then decide. Locked: 429 with `Retry-After`, even with a correct password. Same message for any wrong password. Verify is capped by a `BoundedSemaphore(2)`.
9. Throttle: per IP 5 failures in 5 min gives 15 min lock. Global 20 failures in 15 min gives 15 min lock. A success clears the IP count. Counters keyed by the peer IP (never `X-Forwarded-For`). The per-IP table has a cap of 1,024 keys (oldest dropped).
10. Re-auth: POST `/reauth` verifies the password the same way (same throttle), rotates the session, sets `reauth_at`. `require_recent_auth` accepts `reauth_at` less than 5 min old, else 303 to `/reauth?next=<allowlisted path>`. `next` maps to a fixed tuple of paths. Anything else gives `/`. A test-only route proves the dependency.
11. Audit: migration 0003 creates `admin_audit (id bigserial PK, ts timestamptz NOT NULL DEFAULT now(), event text NOT NULL CHECK (event IN (...)), client_ip inet, detail jsonb NOT NULL DEFAULT '{}')`. The app role gets INSERT and SELECT only. Index on `(ts)`. Events: `login_ok`, `login_failed`, `lockout`, `logout`, `reauth_ok`, `reauth_failed`, `csrf_rejected`, `session_expired` is not audited. `detail` holds no secret and is built from a fixed key set. `AuditWriter.record` never raises: a DB error or no URL writes `audit event=<name> ip=<ip>` to the log (class name only for errors).
12. Headers: `form-action 'self'` on all web paths (the logout button is a POST form on every page; the login and re-auth forms post to themselves). It was `'none'` in #35. No inline script or style. Changed during build (2026-12-01): the first draft kept `'none'` on other pages, which would block the logout button in a browser. Retention (#37) does not touch `admin_audit` in this issue (follow-up: a retention rule for audit rows).
13. Logs and pages never show a password, session id, CSRF token, hash or cookie value. Tests capture logs and responses and search for the test values.
14. Docs: update `docs/guides/web-ui.md` (login, `ota-admin-hash`, `.env` values, restart effect), `docs/data-model.md` (table), `docs/security.md` (Web UI status).

## Review fixes (2026-12-02)
Security review findings, changed rules:
- Rule 8: `LoginThrottle.begin(ip)` reserves an attempt before the verify. It refuses (429) when in-flight plus recent failures for the IP reach the limit, or when a lock is active, so a locked or full IP does no verify. After the verify the lock is read again: a lock made meanwhile refuses even a matching password. A success calls `record_success` and clears. More than 8 requests waiting for the verify slots get 429 at once (`Retry-After: 1`). The login and re-auth form bodies are capped at 4 KB (413, checked on `Content-Length` and on the streamed length before parsing). `csrf_rejected` audit rows are limited to 10 per minute per process; later ones go to the log only.
- Rule 9: the per-IP table never drops an IP with an active lock or an attempt in flight. When the table is full of those, new IPs count as locked for 60 s (fail closed).
- Rule 12: `mount_web` logs a WARNING when `OTA_WEB_COOKIE_SECURE` is false and the allowlist holds a non-loopback address (no raise).

## Review (2026-12-01)
Architect pass by the lead on all four paths. Path 2 is not feasible without breaking E4 and C7. Path 3 breaks E9 after a restart. A dba pass on migration 0003 runs in the build stage, and the review stage runs the security pass because this change touches auth and secrets.

## Consequences
- New dependency `argon2-cffi`, new settings, migration 0003, new CLI.
- The #35 pages need login. The #35 `admin_guard` stays as the first check.
- Follow-ups: write forms that call `require_recent_auth` and fail closed when the audit insert fails. A retention rule for `admin_audit`. Lockout and sessions are lost on restart (accepted). A trusted-proxy mode for TLS and `Secure` cookies.
- OPEN: none.

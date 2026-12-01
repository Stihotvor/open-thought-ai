# Requirements: admin login (issue #36)

Issue #36 (M5): admin login with argon2, CSRF, rate limit, audit log and re-auth for dangerous actions.
Sources: `docs/security.md:25-31`, `docs/architecture.md:126`, `docs/data-model.md`, `docs/design/web-pages/decision.md`, `server/src/ota_server/web/` (`guard.py`, `routes.py`, `headers.py`), `config.py`, `ratelimit.py`.
Each answer marked `Self-answer` comes from the docs with the safest default. The user may change it.

## Business Goals
- G1. The owner opens the five #35 pages from the LAN after login. Today only loopback peers can.
- G2. The login unlocks write forms in a later issue. Those forms need CSRF, re-auth and an audit log.
- G3. Scope: login, logout, session, rate limit and lockout, CSRF and Origin check, re-auth mechanism, audit log table and writer. No write form, no HTMX, no settings-to-DB move, no Qdrant purge.

## Technical Constraints
- C1. One admin. The password hash is an argon2id hash in env `OTA_ADMIN_PASSWORD_HASH` (from `.env`). The plain password is never stored, logged or read from a file by the server.
- C2. Self-answer: a CLI `ota-admin-hash` reads the password with `getpass` and prints the hash. The owner pastes it into `.env`. The CLI takes no password in argv.
- C3. Session cookie: `HttpOnly`, `SameSite=Strict`, `Secure` when the request is HTTPS (`OTA_WEB_COOKIE_SECURE`, default auto from scheme is not safe behind a proxy, so an explicit setting). The session id is at least 256 random bits.
- C4. CSRF token on every state-changing route (POST), plus an `Origin` check. Login and logout are POST.
- C5. Login rate limit and lockout. Self-answer: 5 failures per client IP in 5 minutes gives 15 minutes of lockout for that IP. 20 failures in 15 minutes from all IPs locks login for 15 minutes (one admin, so a global cap stops spread attacks).
- C6. Re-auth: a dependency `require_recent_auth` for dangerous actions (security.md:30). The user re-enters the password. Self-answer: freshness lasts 5 minutes. No dangerous action exists yet, so a test route proves it.
- C7. Audit log: DB table (new migration 0003), append only for the app role (INSERT and SELECT, no UPDATE or DELETE). Events: login ok, login failed, lockout, logout, re-auth ok or failed. A later issue adds admin changes. Fields hold no password, session id or token.
- C8. Self-answer: the peer allowlist from #35 stays as a first check. Login is the second check. The owner adds LAN addresses to the allowlist to reach the pages.
- C9. Session lifetime. Self-answer: idle timeout 30 minutes, absolute 8 hours.
- C10. Web stays off by default. With the web on and no `OTA_ADMIN_PASSWORD_HASH`, the server refuses to start (fail closed), not "open".
- C11. `/healthz` and the device WebSocket do not change. One uvicorn worker (already required).
- C12. CSP keeps `form-action 'self'` only on the login and re-auth pages. Other pages keep `'none'`. No inline script or style.
- C13. Tests: 90% coverage, unit tests with fakes, Postgres integration only on a throw-away container.

## Edge Cases
- E1. Wrong password and unknown user give the same message and similar time. There is one user, so no user name field.
- E2. Locked out: the answer is 429 with `Retry-After`. A correct password during lockout does not log in.
- E3. Password hash malformed or wrong algorithm in env: startup error naming the setting, not its value.
- E4. Database down or no `OTA_DATABASE_URL`: login still works. The audit event goes to the server log (event name and time, no secrets). Self-answer. Write forms in a later issue must fail closed when the audit insert fails.
- E5. Server restart: sessions end if they live in memory. Lockout counters reset.
- E6. Open redirect: the `next` target is a fixed path from an allowlist of page paths, never a URL.
- E7. Login from a client not in the allowlist: 404 as in #35.
- E8. Expired or unknown session cookie: redirect to login (GET) or 303 to login (POST). The stale cookie is cleared.
- E9. Session fixation: a new session id on login and on re-auth. Logout deletes the session.
- E10. A forged `Origin`, a missing CSRF token or a wrong one: 403 and an audit event.

## Failure Modes
- F1. A login or audit failure never stops the voice path or `/healthz`.
- F2. A leak of a password, session id, CSRF token or hash into a log, page, audit row or error message is a hard failure. Tests grep logs and responses.
- F3. Timing: password check runs on every login attempt, also during lockout check order, so a lockout does not reveal if the password was right.
- F4. argon2 verify is CPU heavy. Verify runs in the threadpool and is bounded by the rate limit.

## Key requirements
- K1. No page and no write route works without a valid session.
- K2. Brute force is limited per IP and in total.
- K3. Every auth event is auditable without secrets.

# QA cases: admin login (issue #36)

Kind is the test level: unit, http, integration (throw-away Postgres), manual. Test password: "Tr0ub4dor-test-9". Client IPs: 127.0.0.1 is in the allowlist, 10.0.0.5 is not unless stated.

### QA-100 Correct password logs in
- Covers: G1, K1, C1
- Type: functional
- Kind: http
- Given the allowlist holds 127.0.0.1 and the hash matches "Tr0ub4dor-test-9"
- When the client GETs /login, then POSTs /login with that password, the form token and a matching Origin
- Then the response is 303 to / and sets cookie ota_session

### QA-101 Wrong password is refused
- Covers: E1, K1
- Type: failure
- Kind: http
- Given the same setup and a fresh login form
- When the client POSTs /login with password "wrong-pass-1"
- Then the response is HTTP 401 with the login page, no ota_session cookie is set, and the page shows "Invalid password"

### QA-102 Same message and similar time for any wrong password
- Covers: E1, F3
- Type: security
- Kind: http
- Given two attempts: password "wrong-pass-1" and an empty password
- When the client POSTs each
- Then the status and message text are identical and the median time of 20 runs of each differs by less than 50 ms

### QA-103 Missing password field
- Covers: E1
- Type: edge
- Kind: http
- Given a valid form token and Origin
- When the client POSTs /login with no password field
- Then the response is HTTP 401 or 422 with no session cookie and no stack trace in the body

### QA-104 Fifth failure from one IP locks that IP
- Covers: C5, K2, E2
- Type: functional
- Kind: unit
- Given a clock at 12:00:00 and 4 failures from 127.0.0.1 within 5 minutes
- When a fifth wrong password arrives from 127.0.0.1
- Then the next attempt gets HTTP 429 with header Retry-After between 1 and 900

### QA-105 Four failures do not lock
- Covers: C5
- Type: edge
- Kind: unit
- Given 4 failures from 127.0.0.1 in 5 minutes
- When the correct password is posted
- Then the login succeeds

### QA-106 Failures older than 5 minutes do not count
- Covers: C5
- Type: edge
- Kind: unit
- Given 4 failures at 12:00:00 and the clock moves to 12:05:01
- When a fifth wrong password arrives
- Then the IP is not locked (count is 1)

### QA-107 IP lock ends after 15 minutes
- Covers: C5
- Type: edge
- Kind: unit
- Given 127.0.0.1 locked at 12:00:00
- When the clock is 12:15:01 and the correct password is posted
- Then the login succeeds

### QA-108 Global lock after 20 failures from many IPs
- Covers: C5, K2
- Type: security
- Kind: unit
- Given 20 failures within 15 minutes from 20 different IPs, 1 each
- When the correct password is posted from a 21st IP
- Then the response is 429 with Retry-After of at most 900

### QA-109 Correct password during lockout is refused
- Covers: E2, F3
- Type: security
- Kind: http
- Given 127.0.0.1 is locked
- When the client POSTs the correct password "Tr0ub4dor-test-9"
- Then the response is 429, no ota_session cookie is set, and the body is the same as for a wrong password during lockout

### QA-110 Verify runs during lockout
- Covers: F3, F4
- Type: security
- Kind: unit
- Given a locked IP and a counting fake for the password check
- When the client POSTs any password
- Then the fake was called once

### QA-111 Success clears the IP failure count
- Covers: C5
- Type: edge
- Kind: unit
- Given 3 failures from 127.0.0.1
- When a correct login succeeds, then 4 more failures arrive
- Then the IP is not locked after those 4

### QA-112 Per-IP table is capped at 1,024 keys
- Covers: decision rule 2 and 9
- Type: performance
- Kind: unit
- Given 2,000 failures, each from a different IP
- When the table size is read
- Then it is at most 1,024 and the oldest IPs are dropped

### QA-113 Missing CSRF token on session route
- Covers: C4, E10
- Type: security
- Kind: http
- Given a logged-in session
- When the client POSTs /logout without the token field
- Then the response is 403, the session stays valid, and one csrf_rejected audit event exists

### QA-114 Wrong CSRF token
- Covers: C4, E10
- Type: security
- Kind: http
- Given a logged-in session
- When the client POSTs /logout with token "AAAA-wrong"
- Then the response is 403 and a csrf_rejected audit event exists

### QA-115 Forged Origin
- Covers: C4, E10
- Type: security
- Kind: http
- Given a logged-in session, Host "192.168.1.10:8080" and the correct token
- When the client POSTs /logout with Origin "http://evil.example"
- Then the response is 403 and a csrf_rejected audit event exists

### QA-116 Referer used when Origin is absent
- Covers: C4
- Type: edge
- Kind: http
- Given a logged-in session, the correct token, no Origin header
- When the client POSTs /logout with Referer "http://evil.example/x", then again with a Referer host equal to Host
- Then the first gets 403 and the second gets 303

### QA-117 Login double-submit mismatch
- Covers: C4, decision rule 7
- Type: security
- Kind: http
- Given a login form fetched twice (the cookie ota_login_csrf holds the second value)
- When the client POSTs the first form's token with the correct password
- Then the response is 403, no session is created, and a csrf_rejected audit event exists

### QA-118 Login without the double-submit cookie
- Covers: C4
- Type: security
- Kind: http
- Given no ota_login_csrf cookie
- When the client POSTs /login with the correct password and any token
- Then the response is 403

### QA-119 Login CSRF cookie is new on each GET
- Covers: decision rule 7
- Type: functional
- Kind: http
- Given two GETs of /login
- When the cookie values are compared
- Then they differ, and the cookie has HttpOnly and SameSite=Strict

### QA-120 Session cookie flags
- Covers: C3
- Type: security
- Kind: http
- Given a login with the secure setting false, then with it true
- When the Set-Cookie header of ota_session is read
- Then both have HttpOnly, SameSite=Strict, Path=/; only the second has Secure

### QA-121 Session id strength
- Covers: C3
- Type: security
- Kind: unit
- Given 1,000 sessions created
- When the ids are compared
- Then all are unique and each has at least 43 URL-safe characters

### QA-122 Idle expiry at 30 minutes
- Covers: C9, E8
- Type: edge
- Kind: unit
- Given a login at 12:00 and a request at 12:29, then a request at 12:59:01 (idle 30:01)
- When each request goes to the status page
- Then the first returns 200 and the second returns 303 to /login with the cookie cleared

### QA-123 Absolute expiry at 8 hours
- Covers: C9
- Type: edge
- Kind: unit
- Given a login at 12:00 and a request every 20 minutes
- When the clock reaches 20:00:01
- Then the request returns 303 to /login

### QA-124 Unknown cookie value
- Covers: E8
- Type: failure
- Kind: http
- Given the cookie ota_session=forged-value-123
- When the client GETs the settings page, then POSTs /logout
- Then the GET returns 303 to /login and the POST returns 303 to /login, and the cookie is cleared in both

### QA-125 New session id on login
- Covers: E9
- Type: security
- Kind: http
- Given the client sends ota_session=attacker-set-id before login
- When the client logs in with the correct password
- Then the new ota_session value differs from attacker-set-id and the old id gives 303 to /login

### QA-126 Logout deletes the session
- Covers: E9
- Type: functional
- Kind: http
- Given a logged-in session with a valid token
- When the client POSTs /logout, then replays the old cookie on the status page
- Then the logout returns 303 to /login, a logout audit event exists, and the replay returns 303

### QA-127 Repeated logout
- Covers: E8
- Type: edge
- Kind: http
- Given a session that is already logged out
- When the client POSTs /logout again with the old cookie
- Then the response is 303 to /login and no error occurs

### QA-128 Re-auth within 5 minutes passes
- Covers: C6
- Type: functional
- Kind: http
- Given a session that did re-auth at 12:00 and the test-only dangerous route
- When the client calls it at 12:04:59
- Then the response is 200

### QA-129 Stale re-auth redirects with next
- Covers: C6, decision rule 10
- Type: functional
- Kind: http
- Given a session that did re-auth at 12:00
- When the client calls the dangerous route at 12:05:01
- Then the response is 303 to /reauth with next set to that route's allowlisted path

### QA-130 Re-auth rotates the session and sets freshness
- Covers: E9, C6
- Type: security
- Kind: http
- Given a logged-in session and the correct password
- When the client POSTs /reauth
- Then a new ota_session id is set, the old id gives 303, a reauth_ok audit event exists, and the dangerous route returns 200

### QA-131 Re-auth with a wrong password
- Covers: C6, K2
- Type: failure
- Kind: http
- Given a logged-in session
- When the client POSTs /reauth with "wrong-pass-1"
- Then the response is 401, a reauth_failed audit event exists, and the same failure counts toward the per-IP throttle

### QA-132 Open redirect via next
- Covers: E6
- Type: security
- Kind: http
- Given a logged-in session
- When the client POSTs /reauth with next set to "https://evil.example", then "//evil.example", then "/not-a-page"
- Then each success redirects to / and never to the given value

### QA-133 Allowlisted next is honored
- Covers: E6
- Type: functional
- Kind: http
- Given a logged-in session
- When the client re-authenticates with next set to the tools page path
- Then the redirect goes to the tools page path

### QA-134 Non-allowlisted peer gets 404
- Covers: E7, C8
- Type: security
- Kind: http
- Given the client IP is 10.0.0.5 and not in the allowlist
- When the client GETs /login, POSTs /login, and requests the status page with a valid session cookie
- Then all three return 404 and no session is created

### QA-135 Guard order: allowlist before session
- Covers: decision rule 5
- Type: functional
- Kind: http
- Given no session cookie
- When an allowlisted client requests the status page, and a non-allowlisted client requests it
- Then the first gets 303 to /login and the second gets 404

### QA-136 Every route needs a session
- Covers: K1, decision rule 4
- Type: security
- Kind: unit
- Given the full route list of the web app
- When each route is inspected
- Then every route has the peer guard, and every route except /login and /static has the session check

### QA-137 Every page rejects a request without a session
- Covers: K1
- Type: security
- Kind: http
- Given an allowlisted client with no cookie
- When it requests status, settings, MCP servers, tools, history, conversation, GET /reauth, and POSTs /logout and /reauth
- Then all return 303 to /login

### QA-138 Static files need only the allowlist
- Covers: decision rule 5
- Type: functional
- Kind: http
- Given no session and an allowlisted client, and then a non-allowlisted client
- When each requests the CSS file
- Then the first gets 200 and the second gets 404

### QA-139 Login audit rows in Postgres
- Covers: C7, K3
- Type: functional
- Kind: integration
- Given a throw-away Postgres with migration 0003 and the app role
- When one login ok, one login failed, one lockout, one logout, one reauth_ok and one reauth_failed happen from 127.0.0.1
- Then six rows exist with matching event names, client_ip 127.0.0.1, a timestamp, and detail with no password, session id or token

### QA-140 App role cannot update or delete audit rows
- Covers: C7
- Type: security
- Kind: integration
- Given the app role on a database with 3 audit rows
- When the role runs UPDATE and DELETE on the audit table, then INSERT and SELECT
- Then UPDATE and DELETE fail with a permission error and INSERT and SELECT succeed

### QA-141 Unknown audit event is rejected by the database
- Covers: C7
- Type: failure
- Kind: integration
- Given the audit table
- When an INSERT uses event "admin_deleted_all"
- Then the database rejects it

### QA-142 Database down: login works, audit goes to the log
- Covers: E4, F1
- Type: failure
- Kind: http
- Given the database is unreachable (or no database URL is set)
- When the client logs in with the correct password
- Then the login succeeds and the log has a line with "audit event=login_ok ip=127.0.0.1" and no secret

### QA-143 Audit log line for a DB error shows the class only
- Covers: decision rule 11
- Type: security
- Kind: unit
- Given a fake DB that raises an error whose message contains "SECRET-DSN-xyz"
- When an event is recorded
- Then the call does not raise and the log has the error class name but not "SECRET-DSN-xyz"

### QA-144 Startup fails with no hash
- Covers: C10
- Type: failure
- Kind: unit
- Given the web is on and OTA_ADMIN_PASSWORD_HASH is unset or empty
- When the server starts
- Then startup raises an error that names OTA_ADMIN_PASSWORD_HASH

### QA-145 Startup fails with a bad hash and does not echo it
- Covers: E3, F2
- Type: failure
- Kind: unit
- Given the hash is "plaintext-secret-pw", then an argon2i hash, then a bcrypt hash
- When the server starts
- Then each start fails, the error names OTA_ADMIN_PASSWORD_HASH and does not contain the value

### QA-146 Web off needs no hash
- Covers: C10, C11
- Type: edge
- Kind: unit
- Given the web is off and no hash is set
- When the server starts
- Then it starts, /healthz returns 200 and the device WebSocket accepts a connection

### QA-147 CLI prints an argon2id hash
- Covers: C2
- Type: functional
- Kind: manual
- Given a terminal
- When the owner runs ota-admin-hash and types "Tr0ub4dor-test-9" at the hidden prompt
- Then one line starting with "$argon2id$" prints, the password is not echoed, and the hash verifies in the login test

### QA-148 CLI refuses a password in argv
- Covers: C2
- Type: security
- Kind: unit
- Given the CLI
- When it runs with the argument "Tr0ub4dor-test-9"
- Then it exits with an error and does not print a hash

### QA-149 No secret in logs, pages or audit
- Covers: F2, K3, decision rule 13
- Type: security
- Kind: http
- Given log capture on, password "Tr0ub4dor-test-9", and the hash from env
- When the client runs login ok, login fail, CSRF fail, re-auth, lockout and logout
- Then no log line, response body, header (other than Set-Cookie) or audit row contains the password, the hash, a session id, or a CSRF token

### QA-150 X-Forwarded-For is ignored
- Covers: K2, decision rule 9
- Type: security
- Kind: http
- Given the peer is 127.0.0.1 and 5 failures were sent with X-Forwarded-For set to a different value each time
- When the sixth attempt arrives with X-Forwarded-For "203.0.113.9"
- Then the response is 429, and the audit client_ip is 127.0.0.1

### QA-151 CSP form-action only on login and re-auth
- Covers: C12
- Type: security
- Kind: http
- Given a logged-in session
- When the client requests /login, /reauth, the status page and the settings page
- Then the CSP has form-action 'self' on the first two and form-action 'none' on the other two, and no page has an inline script or style

### QA-152 Restart ends sessions and lockouts
- Covers: E5
- Type: edge
- Kind: manual
- Given a logged-in session and a locked IP
- When the owner restarts the server
- Then the old cookie gives 303 to /login and the locked IP can try again

### QA-153 Session store is capped and swept
- Covers: decision rule 2
- Type: performance
- Kind: unit
- Given 100,000 logins and a clock that moves 9 hours
- When the sweep runs
- Then expired sessions are gone and the store size never exceeds its cap

### QA-154 Concurrent verify is bounded
- Covers: F4
- Type: performance
- Kind: unit
- Given 10 simultaneous login posts and a slow fake verify
- When they run
- Then at most 2 verifies run at the same time and /healthz still answers in under 500 ms

### QA-155 Audit failure does not stop the voice path
- Covers: F1
- Type: failure
- Kind: integration
- Given the database stops during a device WebSocket session
- When 5 logins are attempted
- Then the WebSocket stays open and /healthz returns 200

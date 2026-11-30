# QA cases: web pages (issue #35)

Page paths are not fixed in the requirements. Cases name pages by title: status, settings, MCP servers, tools, history, conversation.

### QA-001 Loopback IPv4 reaches a page
- Covers: C6, T1
- Type: functional
- Given the web pages are on and a client connects from 127.0.0.1
- When the client requests the status page
- Then the response is HTTP 200 with HTML

### QA-002 Loopback IPv6 reaches a page
- Covers: C6, T1
- Type: functional
- Given the web pages are on and a client connects from ::1
- When the client requests the tools page
- Then the response is HTTP 200

### QA-003 LAN client is refused
- Covers: E11, M6, T1
- Type: security
- Given the web pages are on and a client connects from 192.168.1.50
- When the client requests the history page
- Then the response is HTTP 404

### QA-004 Forged forwarded header is ignored
- Covers: E11, T1
- Type: security
- Given a client connects from 192.168.1.50 and sends the header X-Forwarded-For: 127.0.0.1
- When the client requests the settings page
- Then the response is HTTP 404

### QA-005 Unknown client address fails closed
- Covers: F5, T1
- Type: failure
- Given a request arrives with no client address
- When it requests the MCP servers page
- Then the response is HTTP 404

### QA-006 Allowed client list adds a gateway address
- Covers: Decision rule 4, T1
- Type: functional
- Given the allowed client list is "127.0.0.1,::1,172.18.0.1" and a client connects from 172.18.0.1
- When the client requests the status page
- Then the response is HTTP 200

### QA-007 Address outside the allowed list is refused
- Covers: Decision rule 4, T1
- Type: edge
- Given the allowed client list is "127.0.0.1,::1" and a client connects from 172.18.0.1
- When the client requests the status page
- Then the response is HTTP 404

### QA-008 Every web route is guarded
- Covers: M6, T1
- Type: security
- Given the web pages are on and a LAN client connects from 10.0.0.9
- When the client requests each of the five pages and the conversation view
- Then all six responses are HTTP 404 (100 percent)

### QA-009 Web off gives zero routes
- Covers: M9, C5, T1
- Type: functional
- Given the web flag is false
- When the list of app routes is read
- Then it holds 0 web routes and a loopback request for the status page gives HTTP 404

### QA-010 Web off leaves the device path and health check
- Covers: C5, F1, T1
- Type: functional
- Given the web flag is false
- When a device opens the WebSocket and a caller requests the health check
- Then the WebSocket is accepted and the health check returns ok

### QA-011 Web flag is off by default
- Covers: C5, T1
- Type: functional
- Given the web flag is not set in the environment
- When the server starts
- Then 0 web routes exist

### QA-012 Bad web flag stops startup
- Covers: F6, T1
- Type: failure
- Given the web flag is set to "maybe"
- When the server starts
- Then startup fails with a validation error and no port opens

### QA-013 Security headers on a 200
- Covers: M7, C4, T1
- Type: security
- Given the web pages are on
- When a loopback client requests each of the five pages
- Then each response has the CSP "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'", X-Content-Type-Options nosniff, Referrer-Policy no-referrer and Cache-Control no-store

### QA-014 Security headers on a 404
- Covers: M7, T1
- Type: security
- Given the web pages are on
- When a LAN client requests the status page
- Then the 404 response has all four security headers

### QA-015 Security headers on a 500
- Covers: M7, F3, T1
- Type: failure
- Given a page template raises an error
- When a loopback client requests that page
- Then the response is HTTP 500 with a generic page and all four security headers

### QA-016 No inline script or style
- Covers: C4, C3, T6
- Type: security
- Given the template files
- When they are searched for "|safe", "Markup(", "<script" and "style="
- Then the search finds 0 matches

### QA-017 Template error hides detail
- Covers: F3, T1
- Type: failure
- Given a template error with class name "UndefinedError"
- When a loopback client requests the page
- Then the body has no stack trace and the log line holds "UndefinedError" only

### QA-018 Proxy headers are off
- Covers: Decision rule 4, T1
- Type: security
- Given the server start command
- When its options are read
- Then proxy header trust is off

### QA-019 XSS in turn text
- Covers: E6, M5, T6
- Type: security
- Given a turn with content "<script>alert(1)</script>"
- When a loopback client opens the conversation view
- Then the HTML holds "&lt;script&gt;alert(1)&lt;/script&gt;" and no raw "<script>"

### QA-020 XSS in tool description
- Covers: E6, M5, T6
- Type: security
- Given a live tool with description "<script>alert(1)</script>"
- When a loopback client opens the tools page
- Then the HTML holds "&lt;script&gt;" and no raw "<script>"

### QA-021 XSS in server name
- Covers: E6, M5, T6
- Type: security
- Given an MCP server named "<script>alert(1)</script>"
- When a loopback client opens the MCP servers page
- Then the HTML holds "&lt;script&gt;" and no raw "<script>"

### QA-022 XSS in tool name and attribute quotes
- Covers: E6, T6
- Type: security
- Given a tool named `x" onmouseover="alert(1)`
- When a loopback client opens the tools page
- Then the quote characters appear as &quot; and no active attribute is created

### QA-023 No secrets on five pages
- Covers: M4, C10, T6
- Type: security
- Given the database URL "postgresql://app:S3cr3tPw@db:5432/ota", a header value "Bearer tok-abc123", a stdio env value "sk-live-999" and the env value MCP_SECRET_GITHUB="ghp_zzz"
- When a loopback client opens status, settings, MCP servers, tools and history
- Then none of "S3cr3tPw", "tok-abc123", "sk-live-999" and "ghp_zzz" appears in any page (0 hits)

### QA-024 Header names and secret env names only
- Covers: C10, T4
- Type: functional
- Given an HTTP MCP server with header "Authorization" taken from MCP_SECRET_GITHUB
- When a loopback client opens the MCP servers page
- Then the page shows "Authorization" and "MCP_SECRET_GITHUB" and no value

### QA-025 No stdio args or env on page
- Covers: Decision rule 11, T4
- Type: security
- Given a stdio server with args "--token=abc777" and env API_KEY=xyz888
- When a loopback client opens the MCP servers page
- Then "abc777" and "xyz888" are absent

### QA-026 System prompt shows length only
- Covers: Decision rule 10, T3
- Type: security
- Given a stored system prompt of 120 characters starting "You are a private assistant"
- When a loopback client opens the settings page
- Then the page shows "120" and not the text

### QA-027 Settings sources and not-used labels
- Covers: C9, T5
- Type: functional
- Given the DB row has retention_days 90 and other values set
- When a loopback client opens the settings page
- Then env values carry the label "env", DB values carry "db", retention_days 90 is used and the other DB values show "not used yet"

### QA-028 No database URL on status
- Covers: E1, T4
- Type: edge
- Given no database URL is set
- When a loopback client opens the status page
- Then the response is HTTP 200 and shows "database: not configured"

### QA-029 No database URL on history and settings
- Covers: E1, T5
- Type: edge
- Given no database URL is set
- When a loopback client opens history, then settings
- Then both return HTTP 200 with "Database not configured" and no stack trace

### QA-030 Database down on history
- Covers: E2, T5
- Type: failure
- Given the database refuses connections
- When a loopback client opens the history page
- Then the response is HTTP 503 with "Database unavailable" and the log holds the exception class name only, not the URL

### QA-031 Database down on settings
- Covers: E2, T5
- Type: failure
- Given the database refuses connections
- When a loopback client opens the settings page
- Then the response is HTTP 503 with "Database unavailable"

### QA-032 Database down on status
- Covers: Decision rule 8, T4
- Type: failure
- Given the database refuses connections
- When a loopback client opens the status page
- Then the response is HTTP 200 and shows "database: unavailable"

### QA-033 Slow query times out
- Covers: E2, Decision dba rule 6, T3
- Type: failure
- Given a history query that runs longer than 3 seconds
- When a loopback client opens the history page
- Then the response is HTTP 503 and the log holds "QueryCanceled" only

### QA-034 Lock wait gives 503
- Covers: dba rule 6, T3
- Type: failure
- Given another session holds a lock on the needed table for more than 1 second
- When a loopback client opens the history page
- Then the response is HTTP 503

### QA-035 Voice path survives database outage
- Covers: F1, T7
- Type: failure
- Given the database is down
- When a caller requests the health check and a device opens the WebSocket
- Then the health check returns ok and the WebSocket is accepted

### QA-036 Voice path survives template failure
- Covers: F1, F3
- Type: failure
- Given a template raises an error
- When the broken page is requested, then the health check
- Then the page gives 500 and the health check returns ok

### QA-037 Connection closes after error
- Covers: F2, T3
- Type: failure
- Given a query raises an error
- When the request ends
- Then the connection is closed and the semaphore slot is free

### QA-038 No conversations
- Covers: E3, T5
- Type: edge
- Given the database holds 0 conversations
- When a loopback client opens the history page
- Then the page shows "No conversations yet"

### QA-039 First page holds 50 rows
- Covers: E4, T5
- Type: functional
- Given 120 conversations with distinct end times
- When a loopback client opens the history page
- Then 50 rows show, the newest first, and a next link exists

### QA-040 Exactly 50 conversations
- Covers: E4, T5
- Type: edge
- Given exactly 50 conversations
- When a loopback client opens the history page
- Then 50 rows show and no next link exists

### QA-041 Exactly 51 conversations
- Covers: E4, T5
- Type: edge
- Given exactly 51 conversations
- When a loopback client opens the history page
- Then 50 rows show, a next link exists and page 2 shows 1 row

### QA-042 Equal timestamps lose no row
- Covers: E4, T7
- Type: edge
- Given 120 conversations that all share the end time 2026-11-01T10:00:00.000000Z
- When a loopback client follows next links from page 1 to the end
- Then the 3 pages show 120 distinct conversations, none twice, none missing

### QA-043 Open conversation uses start time
- Covers: E4, T5
- Type: edge
- Given one conversation with no end time started at 2026-11-02 and another ended at 2026-11-01
- When a loopback client opens the history page
- Then the open conversation is listed first

### QA-044 List shows no turn text
- Covers: E5, T5
- Type: functional
- Given a conversation with a turn "my bank PIN is 4821"
- When a loopback client opens the history page
- Then "4821" does not appear

### QA-045 Turn cut at 500 characters
- Covers: E5, T3
- Type: functional
- Given a turn of 501 characters
- When a loopback client opens its conversation view
- Then the page shows the first 500 characters and a "truncated" marker

### QA-046 Turn of exactly 500 characters
- Covers: E5, T3
- Type: edge
- Given a turn of exactly 500 characters
- When a loopback client opens its conversation view
- Then the page shows all 500 characters and no marker

### QA-047 Turn paging in a long conversation
- Covers: E4, T5
- Type: functional
- Given a conversation with 120 turns
- When a loopback client follows next links from the first view
- Then the views show 50, 50 and 20 turns in order with no repeat

### QA-048 Bad cursor gives page 1
- Covers: E10, T3
- Type: negative
- Given 60 conversations
- When a loopback client requests history with the cursor "not-a-cursor"
- Then the response is HTTP 200 and shows the same 50 rows as page 1

### QA-049 Unknown id in cursor gives page 1
- Covers: E10, T3
- Type: negative
- Given 60 conversations and a cursor with a well-formed but unknown id
- When a loopback client opens history with that cursor
- Then the response is HTTP 200 with a valid page

### QA-050 Malformed conversation id
- Covers: Decision rule 13, T5
- Type: negative
- Given the web pages are on
- When a loopback client opens the conversation view for id "12345"
- Then the response is HTTP 404

### QA-051 Unknown conversation id
- Covers: Decision rule 13, T5
- Type: negative
- Given no conversation has id 00000000-0000-4000-8000-000000000000
- When a loopback client opens the conversation view for that id
- Then the response is HTTP 404

### QA-052 SQL text in cursor and id
- Covers: dba rule 7, T3
- Type: security
- Given the web pages are on
- When a loopback client sends the cursor "'; DROP TABLE turn;--" and the conversation id "' OR 1=1"
- Then history shows page 1, the conversation view gives 404 and the turn table is unchanged

### QA-053 Repeated page request
- Covers: F2, M3, T3
- Type: negative
- Given 10 identical history requests in a row
- When all complete
- Then each shows the same rows and 0 connections stay open

### QA-054 Write attempt on web connection
- Covers: dba rule 7, T7
- Type: security
- Given a web database connection in its transaction
- When an INSERT into conversation is run
- Then the database refuses it as read-only

### QA-055 Write methods refused
- Covers: G3, G4
- Type: negative
- Given the web pages are on
- When a loopback client sends POST to the settings page
- Then the response is HTTP 405 or 404 and no data changes

### QA-056 Connection cap
- Covers: C7, dba rule 4, T3
- Type: performance
- Given 3 requests hold web connections and a 4th history request arrives
- When the 4th waits more than 2 seconds
- Then it gets HTTP 503 and the database never sees more than 3 web connections

### QA-057 One connection per request
- Covers: M3, T7
- Type: performance
- Given a count of opened connections
- When a loopback client loads each page once
- Then each request opens at most 1 connection

### QA-058 Latency under load data
- Covers: M1, T7
- Type: performance
- Given 10,000 conversations and 200,000 turns
- When each of the five pages is requested 100 times
- Then the p95 of each page is under 300 ms

### QA-059 List query uses the index
- Covers: M2, T7
- Type: performance
- Given 10,000 conversations
- When EXPLAIN runs on the history list query with a cursor
- Then the plan has Index Scan Backward, no Sort and the row compare in Index Cond

### QA-060 Turn query avoids Seq Scan
- Covers: M2, T7
- Type: performance
- Given 200,000 turns
- When EXPLAIN runs on the turn query for one conversation
- Then the plan has no Seq Scan on turn

### QA-061 Index swap upgrade
- Covers: dba rule 1, T2
- Type: functional
- Given a database at migration 0001
- When migration 0002 runs
- Then the new index ix_conversation_last_activity_id exists and is valid and the old index ix_conversation_last_activity is gone

### QA-062 Index swap downgrade
- Covers: dba rule 1, T2
- Type: functional
- Given a database at migration 0002
- When the downgrade runs
- Then the old index exists and the new one is gone

### QA-063 Index swap repeated
- Covers: dba rule 1, T2
- Type: negative
- Given a database at migration 0002
- When the upgrade is run again
- Then it finishes with no error and one valid index remains

### QA-064 Retention plan unchanged
- Covers: T2
- Type: performance
- Given the index swap is done
- When EXPLAIN runs on the retention query
- Then the plan shows no Sort

### QA-065 Integration tests skip without database
- Covers: C12, T7
- Type: edge
- Given OTA_TEST_DATABASE_URL is not set
- When the test suite runs
- Then the integration tests skip and the gate stays green

### QA-066 Configured server not connected
- Covers: E7, T4
- Type: failure
- Given the servers file lists "notes" and "calendar" and only "notes" connected
- When a loopback client opens the MCP servers page
- Then "calendar" shows "not connected" and "notes" shows live

### QA-067 Live server with zero tools
- Covers: E7, T4
- Type: edge
- Given server "empty" connected but admitted 0 tools
- When a loopback client opens the MCP servers page
- Then "empty" shows "not connected"

### QA-068 Empty servers file
- Covers: E8, T4
- Type: edge
- Given the servers file is empty
- When a loopback client opens the MCP servers page
- Then the page shows "No MCP servers configured"

### QA-069 Missing servers file
- Covers: E8, T4
- Type: edge
- Given no servers file exists
- When a loopback client opens the MCP servers page
- Then the page shows "No MCP servers configured" with HTTP 200

### QA-070 Tools page content
- Covers: Decision rule 12, E9, T4
- Type: functional
- Given a live tool "notes__add" with description "Add a note" that needs confirm
- When a loopback client opens the tools page
- Then the page shows the full name, the description and the confirm flag and no stale marker

### QA-071 Pages open no MCP connection
- Covers: F4, T4
- Type: functional
- Given a count of MCP connections and tool calls
- When a loopback client opens the MCP servers and tools pages
- Then both counts stay at 0

### QA-072 Status page content
- Covers: Decision rule 9, T4
- Type: functional
- Given the database is up, 3 servers are configured, 2 are live and 7 tools are live
- When a loopback client opens the status page
- Then the page shows database up, 3 configured, 2 live, 7 tools and the package version

### QA-073 Web coverage gate
- Covers: M8, T6
- Type: functional
- Given the web unit tests
- When the suite runs with coverage on the web package
- Then line coverage is 90 percent or more

### QA-074 Docker gateway smoke test
- Covers: OPEN docker bridge, T8
- Type: edge
- Given the stack runs in Docker with the gateway address in the allowed list
- When a request comes from the host and another from a LAN client
- Then the host gets 200 and the LAN client gets 404. OPEN: userland proxy behaviour is not tested yet.

### QA-075 Guide covers the required terms
- Covers: T8
- Type: functional
- Given the web guide
- When it is searched for OTA_WEB_ALLOWED_CLIENTS, "one worker", indisvalid and "SSH tunnel"
- Then 4 or more matches are found

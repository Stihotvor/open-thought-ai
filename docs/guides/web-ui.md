# Web UI

The web pages are off by default. Only loopback clients can reach them. Follow this guide to enable and reach them.

## Enable
Set `OTA_WEB_ENABLED=true` in `.env`. The default is `false`. With the default, the server serves no web page.

## Allowed clients
`OTA_WEB_ALLOWED_CLIENTS` lists the client addresses the pages accept. The default is `127.0.0.1,::1`. The server answers 404 to any other address.

With Docker port publishing, a request from the host arrives from the bridge gateway address. The server then sees that address, not `127.0.0.1`. Add the bridge gateway address to the list.
1. Run `docker network inspect <network>` and read the `Gateway` value.
2. Set `OTA_WEB_ALLOWED_CLIENTS=127.0.0.1,::1,<gateway>` in `.env`.
3. Restart the stack.

The setup script puts the Docker gateway `172.29.77.1` in `OTA_WEB_ALLOWED_CLIENTS`. With standard Docker, a remote LAN client keeps its own address and cannot reach the admin pages. With rootless Docker or Docker Desktop, every client can look like the gateway. Then the admin pages are open to the LAN with only the password over plain http. Publish the port on `127.0.0.1` or put a TLS proxy in front and set `OTA_WEB_TRUSTED_PROXIES`.

## Admin login
The pages need a login. Make the password hash on your machine. The command asks for the password twice and prints only the hash.

```bash
ota-admin-hash
```

Put the hash in `.env` as `OTA_ADMIN_PASSWORD_HASH=<hash>`. With `OTA_WEB_ENABLED=true` and no valid hash, the server does not start. The error names the setting only.

Open `/login` and enter the password. The session ends after 30 minutes without use or after 8 hours. A server restart ends all sessions and clears the lockout counters.

After 5 wrong passwords from one address in 5 minutes, that address waits 15 minutes. After 20 wrong passwords from all addresses in 15 minutes, all logins wait 15 minutes. Set `OTA_WEB_LOGIN_GLOBAL_LIMIT` to change the 20. The value 0 turns the global lock off. The answer is 429 with `Retry-After`. A correct password during a lock does not log in.

Set `OTA_WEB_COOKIE_SECURE=true` when you serve the pages over HTTPS. Without TLS, send the pages only over a trusted network or an SSH tunnel. The server logs a warning when the flag is off and the allowlist holds a non-loopback address.

Every login, failure, lockout, logout and re-auth writes a row to `admin_audit` (no password, no session id). Without a database the event goes to the server log.

## Access from another machine
The peer allowlist is still the first check. To open the pages from your LAN, add the LAN address of your browser machine to `OTA_WEB_ALLOWED_CLIENTS`. Then log in. An SSH tunnel to `127.0.0.1:8000` also works and needs no change.

Do not add a whole network. For a reverse proxy, see "Proxy in front of the pages" below.

## Stale tools
The server writes the live MCP tools into the database once a day. The Tools page shows "stale" for a stored tool that the server has not listed for 30 days, and "not live" for one that is missing now. The admin deletes a stale tool on the Tools page. The delete needs a re-auth and a CSRF token. The server refuses to delete a live tool or a device tool. A tool whose schema changes is switched off in the database.

## Workers
Run one worker only. The pool budget is 3 connections for web pages and 1 for the retention job. More workers break this budget.

## Failed migration 0002
Migration 0002 builds the index `ix_conversation_last_activity_id`. A failed build can leave an INVALID index. A retry then fails or skips the build.

Check the index before you retry.

```sql
SELECT indexrelid::regclass, indisvalid
FROM pg_index
WHERE indexrelid::regclass::text LIKE '%ix_conversation_last_activity_id';
```

If `indisvalid` is false, drop the index as the owner role. Then run `migrate` again.

```sql
DROP INDEX ota_<id>.ix_conversation_last_activity_id;
```

## Paging note
The history list sorts by last activity. An active conversation moves up the list when it ends. Paging can then skip it or show it twice. Reload the list from the first page to get a clean view.

## Compose smoke check
This check is manual. Run it after you change the compose file or the guard.
1. Start the stack with `docker compose up`.
2. Request a page from the host with `curl http://127.0.0.1:<port>/`. Expect 200.
3. Request a page from a LAN client. Expect 404.

We ran this check on 2026-12-01 (see `docs/design/web-pages/qa/results.md`, QA-074). Without the gateway in the list, the host got 404. With the gateway in the list, the host got 200 and its own LAN address got 404.

Warning: do not trust other containers on the same Docker host. Docker masquerades their requests to the gateway address. They get 200 when the gateway is in the list.

## Pages and forms
All pages need a login. Plain HTML forms do the writes. There is no JavaScript, except on the flasher page.
- Status shows data only.
- A conversation on the History page shows for each answer the time to the first sound, the chat model and the tools with their result (`ok` or an error code). "No answer" with an error code marks a question that failed. "Reply stopped" marks a reply that broke off. The codes are in [protocol.md](../protocol.md).
- History has "Forget everything". It deletes all conversations and clears what the connected device remembers of the talk and the long-term memory. It needs a re-auth and a tick in the box. You cannot undo it. Backups made earlier still hold the conversations: see [backup.md](backup.md#deleted-history-in-old-backups).
- MCP servers adds, changes, turns off and removes remote MCP servers, and allows their tools. Every change needs a re-auth and applies after a restart. Servers of the servers file show as read only. See [mcp-servers.md](mcp-servers.md#add-a-server-on-the-web-page).
- Settings has an edit form for the language, voice, system prompt, volume, retention days, memory retention days and speech cap. A save needs no restart: the connected device gets a new volume at once, the next turn uses the new language, voice, prompt and speech cap, and the next daily purge uses the retention days. The page shows "Restart needed" with the names of the values that the server could not apply, for example after a change with SQL. Save again or run `docker compose restart server`.
- Device has "Regenerate token". It needs a re-auth. The new token shows once. Then reprovision the device.
- Tools has "Delete" for stale tools. It needs a re-auth.
- Flasher (`/flasher`) flashes the firmware over USB from Chrome or Edge. See [user-guide.md](user-guide.md).

Every write adds a row to `admin_audit` in the same transaction. If the audit insert fails, the write fails and the page answers 503.

## Break-glass unlock
When the login lock holds and you cannot wait, run this on the host:

```bash
docker compose exec server ota-admin-unlock
```

The next login attempt clears the lock.

## Proxy in front of the pages
The guard trusts the address of the TCP peer. A reverse proxy on the same host makes every remote client look like the proxy. To fix this, name the proxy as trusted. Then the server reads the client address from `X-Forwarded-For`.
1. Put a TLS proxy in front of the server. It must set `X-Forwarded-For`, `X-Forwarded-Proto` and `Host`.
2. Set `OTA_WEB_TRUSTED_PROXIES` to the IP address of the proxy, as the server sees it.
3. Keep `--no-proxy-headers` on `uvicorn`. The Docker image already sets it. The server does its own check.
4. Set `OTA_WEB_ALLOWED_CLIENTS` to the addresses of the real clients, not of the proxy.
5. Restart the stack.

The recipe, with an example proxy address:

```env recipe
OTA_WEB_ENABLED=true
OTA_WEB_TRUSTED_PROXIES=192.168.1.10
OTA_WEB_ALLOWED_CLIENTS=127.0.0.1,::1,192.168.1.50
OTA_WEB_COOKIE_SECURE=true
OTA_WEB_LOGIN_GLOBAL_LIMIT=20
```

The list takes IP addresses and ranges (CIDR), IPv4 and IPv6. The default is empty. A bad entry stops the start. The server takes the right-most address in `X-Forwarded-For` that is not trusted. If the header is empty or bad, it uses the TCP peer. A request from a peer that is not in the list cannot forge the header.
This also gives the web flasher a secure page: Web Serial needs `https://` or `localhost`.

## Audit retention
The server deletes old `admin_audit` rows once a day, after the conversation phase.
There is no UI for it. The owner sets `audit_retention_days` in SQL. The default is 365. The range is 30..3650.
The SQL function `purge_admin_audit` does the delete. It never removes a row younger than 30 days.
`ota-retention --dry-run` counts the audit rows that would go and deletes nothing.

## Failed login floods
The server limits the audit rows of repeated failed logins. In 15 minutes, each of `login_failed`, `reauth_failed` and the per-address `lockout` gets at most 20 rows of its own.
The server counts the rest and writes one more row with the same event when the 15 minutes end or the server stops. The detail of that row holds `reason` = `rate_limited`, `count`, `ips` (number of addresses, at most 1024), `since` and `until`. `client_ip` is set when all counted attempts came from one address.
Each counted attempt also gives a line with its address in the server log. If the server crashes, the count of the current 15 minutes is lost and only these lines stay.

To count all failed logins, add the summaries:

```sql
SELECT sum(coalesce((detail->>'count')::int, 1)) FROM admin_audit WHERE event = 'login_failed';
```

Attempts that arrive while a lock holds are refused before the password check. They get no audit row.

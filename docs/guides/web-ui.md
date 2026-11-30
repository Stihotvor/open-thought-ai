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

## Access from another machine
Use an SSH tunnel. Forward a local port to `127.0.0.1:8000` on the server host. Then open `http://127.0.0.1:<local port>` on your machine.

Do not add LAN addresses to the list. LAN access waits for issue #36. We accept this. It is the safest default.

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
Do this check by hand.
1. Start the stack with `docker compose up`.
2. Request a page from the host. Expect 200.
3. Request a page from a LAN client. Expect 404.

This check is manual. We have not yet run it on the real stack.

## Do not put the pages behind a proxy
The guard trusts only the address of the TCP peer. A reverse proxy or a tunnel on the same host makes every remote client look like 127.0.0.1. Do not run the pages behind one until the admin login (#36) exists.
Start the server with `--no-proxy-headers` when you run `uvicorn` yourself. The Docker image already does this.

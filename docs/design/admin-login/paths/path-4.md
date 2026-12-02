# Path 4: smallest code
Same behaviour as path 1, with web/auth.py, web/page_auth.py, web/audit.py and small edits to routes, headers and config. Borrows only the injected clock idea from ratelimit.py. Effort S to M. Risk: auth.py grows into one big module.

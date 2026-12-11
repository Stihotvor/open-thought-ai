# Results: delete merged branches (#96)

Check used: PR state MERGED and branch tip equals PR head SHA. Remote deletions ran in the user's terminal, because the git-agent hook blocks `gh api -X DELETE`.

| Branch | PR | Old tip | Local | Remote |
|---|---|---|---|---|
| claude/admin-login-e550f2 | #91 | fbbfabb | deleted | deleted |
| feat/32-alembic-migrations | #82 | 98287fd | deleted | deleted |
| feat/audit-retention | #102 | 5e857ab | deleted | deleted |
| feat/backup-restore | #84 | a92ba52 | deleted | not on remote |
| feat/retention-job | #86 | 07bb9e7 | deleted | deleted |
| feat/role-schema-setup | #83 | 26dee06 | deleted | deleted |
| feat/settings-db | #101 | 1dc6973 | deleted | deleted |
| feat/web-pages | #87 | c913683 | deleted | deleted |
| fix/93-flaky-timing-test | #108 | 5a861b7 | deleted | deleted |
| perf/mcp-client-call-cap-cooldown | #81 | 9dd3d34 | deleted | deleted |
| feat/25-device-error-codes | #106 | d23ac32 | not local | deleted |
| feat/105-firmware-ci | #107 | 96f055e | not local | deleted |
| followup/mcp-registry-sync | #89 | 98b6014 | deleted | not on remote |
| followup/web-db-fail-fast | #90 | e2db988 | deleted | not on remote |
| followup/web-smoke-qa-074 | #88 | 1323a79 | deleted | not on remote |

Worktree `.claude/worktrees/admin-login-e550f2` was removed (clean, no `--force`).

Kept: `main`, `spike/wss` (no PR), worktree `audit-retention-tidy`.

Rollback: `git branch <name> <old tip>`. Push it again if the remote branch is needed.

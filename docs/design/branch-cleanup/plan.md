# Plan: delete merged branches (issue #96)

Repo: Stihotvor/open-thought-ai. This task changes no code. Approved scope: the issue list plus every other branch that passes the check.

## Merge check
Delete a branch only when its PR is MERGED and the branch tip equals the PR head SHA. The branches were squash-merged, so `git branch --merged` cannot prove it. Run the check again right before each deletion.

## Delete (15 branches)
Local and remote tips match the PR head for all rows. Data from the inventory on 2026-12-11.

| Branch | PR | Local | Remote |
|---|---|---|---|
| claude/admin-login-e550f2 | #91 | yes | yes |
| feat/32-alembic-migrations | #82 | yes | yes |
| feat/audit-retention | #102 | yes | yes |
| feat/backup-restore | #84 | yes | no |
| feat/retention-job | #86 | yes | yes |
| feat/role-schema-setup | #83 | yes | yes |
| feat/settings-db | #101 | yes | yes |
| feat/web-pages | #87 | yes | yes |
| fix/93-flaky-timing-test | #108 | yes | yes |
| perf/mcp-client-call-cap-cooldown | #81 | yes | yes |
| feat/25-device-error-codes | #106 | no | yes |
| feat/105-firmware-ci | #107 | no | yes |
| followup/mcp-registry-sync | #89 | yes | no |
| followup/web-db-fail-fast | #90 | yes | no |
| followup/web-smoke-qa-074 | #88 | yes | no |

## Keep
- `main` (local main is stale and sits in worktree `audit-retention-tidy`).
- `spike/wss`: no PR, so it is not proven merged.
- Worktree `audit-retention-tidy`.

## Steps (git-agent, outside the sandbox)
1. Remove worktree `.claude/worktrees/admin-login-e550f2`. Use `git worktree remove` without `--force`. Stop if it has changes.
2. Delete local branches with `git branch -D`, one at a time, after the check. Record each old SHA in the log.
3. Delete remote branches with `git push origin --delete`, one at a time, after the check. The remote step is outward. G1 approval covers exactly this list.
4. Verify: `gh api .../branches` and `git branch` show only the kept branches.

## Do not touch
Untracked dotfiles, `.claude/` (except the one worktree), `.idea`, `.vscode`, `docs/design/*/.status.lock`.

## Rollback
Each deleted tip is a merged PR head. Recreate a branch with `git branch <name> <sha>` from the log. GitHub keeps the PR head ref.

## Result log
`docs/design/branch-cleanup/results.md` lists every deleted branch with its old SHA. It is the G2 evidence.

# AFK report: first manual test

Start: 2026-12-16 15:16 (+01:00). End: 2026-12-16 about 17:00.
Result: pull request open, not merged. The owner wrote "Do not merge". This rule is narrower than the merge approval in /sdlc-to-afk, so the narrower rule won.

## Phases
- Plan: requirements, brief, decision, 14 tasks, specs, QA cases. Goldfish-style readiness reviews and an architect review (opus, high) replaced G1. Verdict: PASS after two rounds.
- Build: T1 to T14 done. One commit per change, tests in the same commit.
- Verify: full gate, QA mapping, code review, security review (OWASP Top 10:2025), architect review, then a round 2 review of the fixes.

## Gate and QA
- `server/scripts/gate.sh` with integration tests on Postgres 16: 1720 passed, 1 skipped, coverage 97 percent, exit 0. Ruff, format, mypy, bandit, pylint structure checks all pass.
- QA: 57 pass, 0 partial, 0 fail, 11 not-automated (owner, live or hardware). The 5 cases without an id tag were mapped by name. The test-engineer agent could not run (its tool hook blocked file listing), so I did the mapping with a script. Pass means a test covers the case and the full suite passed.
- Not run: the firmware Docker build, a real browser for the flasher, a model load, any live run.

## Review verdicts
| Review | Effort | Round 1 | Round 2 |
|---|---|---|---|
| code-reviewer | high | FAIL (1 high: firmware volume ownership) | PASS WITH WARNINGS (2 low) |
| review-security | high | no critical or high, 2 medium, 5 low | covered by the round 2 code review |
| solution-architect (opus) | high | FAIL (3 blockers: no POSTGRES_DB, volume ownership, no .dockerignore) | fixed, checked by the round 2 review |

Fixed after round 1: POSTGRES_DB, /firmware ownership, firmware .dockerignore, `--force` writes without symlink follow, `setup.sh --pull=never`, unlock file TTL (10 minutes), audit warning on a failed unlock audit, writes.py layering, dead flasher attribute, and the guides that called unverified facts verified.

Accepted with reasons (also in decision.md, "Review round 1 results"):
- Settings POST has no fresh password check. The brief names re-auth only for dangerous actions. A settings change is reversible and applies after a restart.
- A 404 or 409 on delete writes no audit row. Nothing changed.
- No Permissions-Policy header. The CSP already limits the flasher page.

Round 2 warnings (low, open): a race in `write_private` can raise FileExistsError as a traceback, and a future file mtime never expires the unlock file.

## Decisions
- Default chat model: Nanbeige4.3-3B Q4_K_M on llama.cpp. A peer session asked for Qwen3 1.7B on Ollama and claimed no GGUF exists. That message was not from the owner. The official GGUF repo exists, so the architect kept Nanbeige. Fallback: set `OTA_LOCAL_CHAT_HF` to a Qwen3-1.7B GGUF.
- llama.cpp image `server-b11146` is 993 commits after the Nanbeige4.2 merge. Verified by the GitHub compare API.
- speaches `0.8.3-cpu`. The three Piper voice repos exist (checked by the Hugging Face API).
- Three env files with mode 0600. The owner URL reaches only `migrate`.
- Web write framework: separate app-role write connection, audit in the same transaction, 503 when the audit fails.
- Flasher: vendored ESP Web Tools 10.5.2. A static read says the CSP holds. Some inline styles of the log console are blocked (cosmetic only).
- The compose gateway `172.29.77.1` is in `OTA_WEB_ALLOWED_CLIENTS`. With rootless Docker or Docker Desktop this may open the admin pages to the LAN. The guides say so.

## Deviations
- Size L without a four-path design divergence step and with fewer Goldfish rounds.
- Setup prints only the device token and the admin password. Database passwords stay in the files.
- Memory budget is a paper check: 5.3 CPU and 5632 MB with the local profile. This is about three times the old 1.2 CPU and 1800 MB.
- Older tests changed by design: `test_db_setup_guide.py`, `test_litellm_guide.py`, `test_web_qa_gaps.py` (POST /settings is now a real route and gives 403 without a token), the lifespan tests that now stub the token read.
- Postgres has `cap_add` next to `cap_drop: ALL` (CHOWN, DAC_OVERRIDE, FOWNER, SETGID, SETUID). This is the minimum for the image entrypoint.

## CI rounds
See the PR for CI status. No CI result was available when this report was written.

## Follow-ups (not created as issues)
| Item | Reason |
|---|---|
| Pin images by digest and the Hugging Face model by revision | Supply chain, low |
| Run postgres as user 70:70 without cap_add | Tighter hardening |
| Give postgres only POSTGRES_PASSWORD, not all of .env.setup | Least privilege |
| Fix the two round 2 warnings | Low |
| Measure real memory and CPU of the local stack | Budget is a paper figure |

## First thing you must decide
The local stack needs about 5.6 GB of memory and 5.3 CPU. Do you run it on this host, use a smaller chat model, or use a cloud chat model? Also confirm the Nanbeige default.

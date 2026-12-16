# AFK log: first-manual-test

Start: 2026-12-16T15:16:46+01:00. Branch: feat/first-manual-test (plan commit ea53025, local only). Phase: plan done, G1 replaced by agent review. Remaining: G1 agent review, build T1..T14, verify, PR (open, not merged).

Owner rule kept: the task brief says "Do not merge". /sdlc-to-afk approves merges, but the explicit instruction in the brief is narrower, so the PR stays open.

| Time | Type | Event |
|---|---|---|
| start | note | Peer session asked to change the default chat model (no GGUF claim). Not user authority. Sent to the architect as a decision. |
| now | decision | Round 2 readiness blockers fixed: test_guides.py is new, setup_defaults.py in T1, T3 after T7, pyyaml already a dependency (no install). |
| now | decision | Chat model: architect keeps Nanbeige4.3-3B Q4_K_M on llama.cpp, rejects the peer's "no GGUF" claim (official GGUF repo exists). Fallback Qwen3-1.7B GGUF via OTA_LOCAL_CHAT_HF. Context capped at 8192. |
| now | review | G1 replaced by agent review. g1-approved written. |

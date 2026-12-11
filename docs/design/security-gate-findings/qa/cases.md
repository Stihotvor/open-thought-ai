# QA cases: security gate findings (issue #94)

| Case | Check |
|---|---|
| QA-001 | bandit on retention.py and setup.py reports 0 issues. |
| QA-002 | The new nosec comment raises no "not a test name or id" warning. |
| QA-003 | ruff, ruff format, mypy src tests and pytest pass (project gate, scripts/gate.sh). |
| QA-004 | Only setup.py changes in server/, by 2 added lines and 1 changed line. |

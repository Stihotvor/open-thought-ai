# Decision: web pages follow-ups (issue #35)

Source: `docs/design/web-pages/decision.md`, section "Follow-ups". The solution-architect role decides because the user is away. No GitHub issue exists for these items. Each PR has no `Closes` line.

## 1. Compose smoke test (QA-074)
- Decision: run the check by hand with a throw-away compose project and env file. Record the result in `qa/results.md`. Fix a defect only if one shows.
- Result: no code defect. Host gets 200 with the gateway in the list. A non-gateway source gets 404. Other containers on the host look like the gateway, so the guide warns about them.
- Grill-me answers (safest default): no database is needed for the check. No real secret is used. The guard stays as it is.

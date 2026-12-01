# Path 2: all in Postgres
Tables admin_session (hashed ids) and audit_log. Lockout counts derived from audit rows. Sessions survive restart. Login fails closed when the DB is down (conflicts with E4, owner locked out in an outage). Retention would need DELETE on audit rows, which conflicts with INSERT-only grant. Effort M. Not feasible without changing E4 and C7.

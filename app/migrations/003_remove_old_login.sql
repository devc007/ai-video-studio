-- Security release, step 2 of 2: the old shared login can do nothing now.
DROP POLICY old_version ON users;
DROP POLICY old_version ON credit_accounts;
DROP POLICY old_version ON jobs;
DROP POLICY old_version ON generation_attempts;
DROP POLICY old_version ON credit_ledger;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM studio_app;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM studio_app;
REVOKE ALL ON SCHEMA public FROM studio_app;
ALTER ROLE studio_app NOLOGIN PASSWORD NULL;

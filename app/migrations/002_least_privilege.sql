-- Security release, step 1 of 2. The old login studio_app continues to work, so a rollback
-- to the previous version is possible. Step 2 (003) removes its access.

ALTER TABLE users ADD COLUMN token_version integer NOT NULL DEFAULT 1;

-- Demo content for the gallery. internal_prompt is the valuable part: it never leaves the server.
CREATE TABLE templates (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    position        integer NOT NULL UNIQUE,
    name            text NOT NULL,
    category        text NOT NULL,
    description     text NOT NULL,
    internal_prompt text NOT NULL
);
INSERT INTO templates (position, name, category, description, internal_prompt)
SELECT n,
       (ARRAY['Bright', 'Calm', 'Bold', 'Classic', 'Playful'])[1 + n % 5] || ' '
         || (ARRAY['product spin', 'street scene', 'studio close-up', 'unboxing'])[1 + n % 4] || ' ' || n,
       (ARRAY['Fashion', 'Food', 'Sports', 'Home', 'Education', 'Travel'])[1 + n % 6],
       'Fictional ad template number ' || n,
       'FICTIONAL INTERNAL PROMPT ' || n || ': camera path, light, pace, and model settings'
FROM generate_series(1, 120) AS n;
ALTER TABLE jobs ADD COLUMN template_id uuid REFERENCES templates(id);

CREATE TABLE audit_log (
    id         bigserial PRIMARY KEY,
    actor_id   uuid NOT NULL REFERENCES users(id),
    action     text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- The API sets app.user_id for each transaction. Without it, the result is NULL and no row matches.
CREATE FUNCTION app_user_id() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;

ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE credit_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE generation_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE credit_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;

-- studio_api: only the rows of the current user, and no access to the users table.
GRANT USAGE ON SCHEMA public TO studio_api, studio_worker;
GRANT SELECT, INSERT ON jobs, credit_ledger TO studio_api;
GRANT SELECT, UPDATE ON credit_accounts TO studio_api;
GRANT SELECT ON generation_attempts TO studio_api;
GRANT USAGE ON SEQUENCE credit_ledger_id_seq TO studio_api, studio_worker;
-- Column permission: internal_prompt is not in the list.
GRANT SELECT (id, position, name, category, description) ON templates TO studio_api;

CREATE POLICY own_jobs_read ON jobs FOR SELECT TO studio_api USING (user_id = app_user_id());
CREATE POLICY own_jobs_create ON jobs FOR INSERT TO studio_api
    WITH CHECK (user_id = app_user_id() AND status = 'queued');
CREATE POLICY own_account_read ON credit_accounts FOR SELECT TO studio_api USING (user_id = app_user_id());
CREATE POLICY own_account_reserve ON credit_accounts FOR UPDATE TO studio_api USING (user_id = app_user_id());
CREATE POLICY own_ledger_read ON credit_ledger FOR SELECT TO studio_api USING (user_id = app_user_id());
CREATE POLICY own_ledger_reserve ON credit_ledger FOR INSERT TO studio_api
    WITH CHECK (user_id = app_user_id() AND entry_type = 'reserve');
CREATE POLICY own_attempts_read ON generation_attempts FOR SELECT TO studio_api
    USING (EXISTS (SELECT 1 FROM jobs WHERE jobs.id = job_id));

-- The API login can only move credits from available to reserved. It cannot add credits.
CREATE FUNCTION api_can_only_reserve() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF current_user = 'studio_api' AND (NEW.available > OLD.available OR NEW.user_id <> OLD.user_id
            OR NEW.available + NEW.reserved <> OLD.available + OLD.reserved) THEN
        RAISE insufficient_privilege USING MESSAGE = 'The API can only reserve credits';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER api_can_only_reserve BEFORE UPDATE ON credit_accounts
    FOR EACH ROW EXECUTE FUNCTION api_can_only_reserve();

-- studio_worker (worker and reconciler): all jobs, but no access to users.
GRANT SELECT, UPDATE ON jobs, credit_accounts TO studio_worker;
GRANT SELECT, INSERT ON credit_ledger TO studio_worker;
GRANT SELECT, INSERT, UPDATE ON generation_attempts TO studio_worker;
GRANT SELECT ON templates TO studio_worker;
CREATE POLICY worker_jobs ON jobs TO studio_worker USING (true);
CREATE POLICY worker_accounts ON credit_accounts TO studio_worker USING (true);
CREATE POLICY worker_ledger ON credit_ledger TO studio_worker USING (true);
CREATE POLICY worker_attempts ON generation_attempts TO studio_worker USING (true);

-- Login and sign-up need the users table. These functions give the API only what it needs.
-- They run as the owner, so each one has a fixed search_path.
CREATE FUNCTION auth_signup(p_email text, p_hash text, p_credits integer) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE new_id uuid;
BEGIN
    INSERT INTO users (email, password_hash) VALUES (p_email, p_hash) RETURNING id INTO new_id;
    INSERT INTO credit_accounts (user_id, available) VALUES (new_id, p_credits);
    IF p_credits > 0 THEN
        INSERT INTO credit_ledger (user_id, entry_type, amount) VALUES (new_id, 'grant', p_credits);
    END IF;
    RETURN new_id;
END $$;

CREATE FUNCTION auth_find(p_email text)
    RETURNS TABLE (id uuid, email text, password_hash text, token_version integer)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$ SELECT id, email, password_hash, token_version FROM users WHERE email = p_email $$;

CREATE FUNCTION auth_session(p_user uuid) RETURNS TABLE (id uuid, email text, role text, token_version integer)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$ SELECT id, email, role, token_version FROM users WHERE id = p_user $$;

-- A higher version cancels all sessions of the user.
CREATE FUNCTION auth_logout(p_user uuid) RETURNS void
    LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$ UPDATE users SET token_version = token_version + 1 WHERE id = p_user $$;

-- The database checks the admin role again and records each use.
CREATE FUNCTION admin_overview(p_admin uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users WHERE id = p_admin AND role = 'admin') THEN
        RAISE insufficient_privilege USING MESSAGE = 'Admin role is necessary';
    END IF;
    INSERT INTO audit_log (actor_id, action) VALUES (p_admin, 'admin_overview');
    RETURN jsonb_build_object(
        'users', (SELECT count(*) FROM users),
        'jobs', (SELECT coalesce(jsonb_object_agg(status, n), '{}') FROM
                 (SELECT status, count(*) AS n FROM jobs GROUP BY status) s),
        'users_with_failed_jobs_24h', (SELECT coalesce(jsonb_agg(f), '[]') FROM
                 (SELECT u.email, count(*) AS failed_jobs FROM jobs j JOIN users u ON u.id = j.user_id
                  WHERE j.status = 'failed' AND j.finished_at > now() - interval '24 hours'
                  GROUP BY u.email ORDER BY count(*) DESC LIMIT 50) f));
END $$;

REVOKE ALL ON FUNCTION auth_signup, auth_find, auth_session, auth_logout, admin_overview FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_signup, auth_find, auth_session, auth_logout, admin_overview TO studio_api;

-- Temporary: the previous version keeps its access until step 2.
CREATE POLICY old_version ON users TO studio_app USING (true);
CREATE POLICY old_version ON credit_accounts TO studio_app USING (true);
CREATE POLICY old_version ON jobs TO studio_app USING (true);
CREATE POLICY old_version ON generation_attempts TO studio_app USING (true);
CREATE POLICY old_version ON credit_ledger TO studio_app USING (true);

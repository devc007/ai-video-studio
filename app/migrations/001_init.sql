-- Users and their credits
CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    role          text NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- The CHECK rules stop a negative balance even if the application has a bug.
CREATE TABLE credit_accounts (
    user_id   uuid PRIMARY KEY REFERENCES users(id),
    available integer NOT NULL DEFAULT 0 CHECK (available >= 0),
    reserved  integer NOT NULL DEFAULT 0 CHECK (reserved >= 0)
);

CREATE TABLE jobs (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid NOT NULL REFERENCES users(id),
    prompt          text NOT NULL,
    status          text NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    cost            integer NOT NULL CHECK (cost > 0),
    idempotency_key text NOT NULL,
    request_id      text NOT NULL,
    -- lease_token identifies the one worker that owns the job now
    lease_token     uuid,
    heartbeat_at    timestamptz,
    next_run_at     timestamptz NOT NULL DEFAULT now(),
    recoveries      integer NOT NULL DEFAULT 0,
    result_url      text,
    error           text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    started_at      timestamptz,
    finished_at     timestamptz,
    UNIQUE (user_id, idempotency_key)
);
CREATE INDEX jobs_user_created ON jobs (user_id, created_at DESC);
CREATE INDEX jobs_active ON jobs (status, next_run_at) WHERE status IN ('queued', 'running');

-- One row for each paid call to the video provider. This is company cost, not user credits.
CREATE TABLE generation_attempts (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id              uuid NOT NULL REFERENCES jobs(id),
    attempt_no          integer NOT NULL CHECK (attempt_no > 0),
    provider            text NOT NULL,
    provider_job_id     text,
    status              text NOT NULL DEFAULT 'running'
                        CHECK (status IN ('running', 'succeeded', 'failed', 'abandoned')),
    provider_cost_paise integer NOT NULL DEFAULT 0 CHECK (provider_cost_paise >= 0),
    error               text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    finished_at         timestamptz,
    UNIQUE (job_id, attempt_no)
);

-- Append-only history of every credit movement
CREATE TABLE credit_ledger (
    id         bigserial PRIMARY KEY,
    user_id    uuid NOT NULL REFERENCES users(id),
    job_id     uuid REFERENCES jobs(id),
    entry_type text NOT NULL CHECK (entry_type IN ('grant', 'reserve', 'charge', 'release')),
    amount     integer NOT NULL CHECK (amount > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (entry_type = 'grant' OR job_id IS NOT NULL)
);
CREATE INDEX credit_ledger_user ON credit_ledger (user_id);
-- A job can reserve only once.
CREATE UNIQUE INDEX one_reserve_per_job ON credit_ledger (job_id) WHERE entry_type = 'reserve';
-- A job can end only once: one charge OR one release, never both and never two.
CREATE UNIQUE INDEX one_settlement_per_job ON credit_ledger (job_id)
    WHERE entry_type IN ('charge', 'release');

-- The application role gets only the access that it needs.
-- It cannot delete rows, change the ledger, change a user, or change the tables.
GRANT USAGE ON SCHEMA public TO studio_app;
GRANT SELECT, INSERT ON users, credit_ledger TO studio_app;
GRANT SELECT, INSERT, UPDATE ON credit_accounts, jobs, generation_attempts TO studio_app;
GRANT USAGE ON SEQUENCE credit_ledger_id_seq TO studio_app;

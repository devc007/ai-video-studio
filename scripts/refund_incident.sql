-- Returns the credits of failed generations after an incident. A second run pays nothing.
-- It is written for the system in docs/POSTMORTEM.md, which deducts credits before the generation.
-- Use: psql -v from='...' -v to='...' -v expected=312 -v apply=false -f refund_incident.sql
\set ON_ERROR_STOP on
BEGIN;
SELECT set_config('refund.expected', :'expected', true) \g /dev/null

-- Start from the money and not from the API logs: these requests never reached the API.
CREATE TEMP TABLE failed ON COMMIT DROP AS
SELECT d.id, d.user_id, d.amount,
       EXISTS (SELECT 1 FROM credit_events r WHERE r.refund_of = d.id) AS already_refunded
FROM credit_events d
LEFT JOIN generations g ON g.key = d.generation_key
WHERE d.kind = 'deduct' AND d.created_at >= :'from' AND d.created_at < :'to'
  AND coalesce(g.status, 'missing') IN ('missing', 'failed');  -- not 'running' and not 'succeeded'

-- Stop if the number is not the same as in the incident report. A person must find the reason.
DO $$ BEGIN
  IF (SELECT count(*) FROM failed) <> current_setting('refund.expected')::int THEN
    RAISE EXCEPTION 'Found % failed deductions, expected %. Nothing was changed.',
      (SELECT count(*) FROM failed), current_setting('refund.expected');
  END IF;
END $$;

SELECT count(*) AS failed_deductions, count(DISTINCT user_id) AS users, sum(amount) AS credits,
       count(*) FILTER (WHERE already_refunded) AS already_refunded FROM failed;

-- The unique index on refund_of makes a double refund impossible, also for two runs at the same time.
WITH paid AS (
  INSERT INTO credit_events (user_id, kind, amount, refund_of)
  SELECT user_id, 'refund', amount, id FROM failed
  ON CONFLICT (refund_of) DO NOTHING RETURNING user_id, amount
), balances AS (
  UPDATE accounts a SET credits = a.credits + p.total
  FROM (SELECT user_id, sum(amount) AS total FROM paid GROUP BY user_id) p
  WHERE a.user_id = p.user_id RETURNING a.user_id
)
SELECT (SELECT count(*) FROM paid) AS refunds_now, (SELECT count(*) FROM balances) AS users_now;

\if :apply
  COMMIT;
  \echo APPLIED
\else
  ROLLBACK;
  \echo DRY RUN, nothing was changed
\endif

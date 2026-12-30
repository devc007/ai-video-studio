#!/usr/bin/env bash
# Tests the refund script of the postmortem in a temporary database with fictional data.
set -euo pipefail
cd "$(dirname "$0")/.."
box="refund-test-$$"
trap 'docker rm -f "$box" >/dev/null 2>&1' EXIT
docker run -d --name "$box" --network none -e POSTGRES_HOST_AUTH_METHOD=trust --tmpfs /var/lib/postgresql/data \
  -v "$PWD/scripts/refund_incident.sql:/refund.sql:ro" postgres:17-alpine >/dev/null
for _ in $(seq 60); do docker exec "$box" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 0.5; done
db() { docker exec -i "$box" psql -h 127.0.0.1 -U postgres -qAt "$@"; }
refund() { # refund EXPECTED APPLY
  db -v from='2026-01-02 10:05+05:30' -v to='2026-01-02 14:10+05:30' -v expected="$1" -v apply="$2" -f /refund.sql 2>&1
}
failures=0
check() { if [ "$2" = "$3" ]; then echo "PASS  $1"; else echo "FAIL  $1: got '$2', expected '$3'"; failures=1; fi; }
credits() { db -c "SELECT sum(credits) FROM accounts"; }

# 150 users with 10 credits. The date is an example of a Friday.
db <<'SQL'
CREATE TABLE accounts (user_id int PRIMARY KEY, credits int NOT NULL CHECK (credits >= 0));
CREATE TABLE generations (key text PRIMARY KEY, status text NOT NULL);
CREATE TABLE credit_events (id bigserial PRIMARY KEY, user_id int NOT NULL REFERENCES accounts, kind text NOT NULL,
  amount int NOT NULL CHECK (amount > 0), generation_key text, refund_of bigint UNIQUE REFERENCES credit_events,
  created_at timestamptz NOT NULL DEFAULT now());
INSERT INTO accounts SELECT n, 10 FROM generate_series(1, 150) n;
-- 312 failed clicks between 10:20 and 14:09, from 140 users: the API has no record of them
INSERT INTO credit_events (user_id, kind, amount, generation_key, created_at)
  SELECT 1 + n % 140, 'deduct', 1, 'lost-' || n, timestamptz '2026-01-02 10:20+05:30' + n * interval '44 seconds'
  FROM generate_series(0, 311) n;
-- Must not get a refund: a success, a job that still runs, and a deduction before the incident
INSERT INTO generations VALUES ('ok', 'succeeded'), ('runs', 'running'), ('early', 'failed');
INSERT INTO credit_events (user_id, kind, amount, generation_key, created_at) VALUES
  (141, 'deduct', 1, 'ok', '2026-01-02 10:06+05:30'), (142, 'deduct', 1, 'runs', '2026-01-02 14:09+05:30'),
  (143, 'deduct', 1, 'early', '2026-01-02 09:00+05:30');
-- Support returned two credits by hand already
INSERT INTO credit_events (user_id, kind, amount, refund_of)
  SELECT user_id, 'refund', amount, id FROM credit_events WHERE generation_key IN ('lost-0', 'lost-1');
UPDATE accounts a SET credits = 10 + (SELECT coalesce(sum(CASE kind WHEN 'refund' THEN amount ELSE -amount END), 0)
  FROM credit_events e WHERE e.user_id = a.user_id);
SQL

before="$(credits)"
out="$(refund 300 true)" && code=0 || code=$?
check "A wrong expected number stops the script" "$code $(grep -c 'Nothing was changed' <<<"$out") $(credits)" "3 1 $before"
out="$(refund 312 false)"
check "The dry run finds 312 deductions, 140 users, 312 credits, 2 refunded already" "$(sed -n 1p <<<"$out")" "312|140|312|2"
check "The dry run changes nothing" "$(credits)" "$before"
out="$(refund 312 true)"
check "The real run makes 310 refunds" "$(sed -n 2p <<<"$out" | cut -d'|' -f1)" "310"
check "The balances are 310 credits higher" "$(credits)" "$((before + 310))"
out="$(refund 312 true)"
check "A second run makes 0 refunds" "$(sed -n 2p <<<"$out")" "0|0"
check "Success, running job, and earlier failure got no refund" \
  "$(db -c "SELECT string_agg(credits::text, ',' ORDER BY user_id) FROM accounts WHERE user_id IN (141, 142, 143)")" "9,9,9"
check "All other users have their 10 credits again" "$(db -c "SELECT count(*) FROM accounts WHERE user_id <= 140 AND credits <> 10")" "0"
exit "$failures"

# Alert runbook

Prometheus evaluates the rules in [alerts.yml](../monitoring/prometheus/alerts.yml) every 10 seconds. Alertmanager sends each alert to `alert-receiver`, which writes it to the logs. A production system must send it to Slack, email, or a pager.

To see received alerts: `docker compose logs alert-receiver`

To follow one failed user journey: `python3 scripts/trace.py <job ID or request ID>`

Run all commands in the repository folder.

## FrontendCannotReachApi

**Critical.** The live web page has an API address that does not work. Every Generate Video click fails.

1. Read the cause: `docker compose logs --tail 5 probe`
2. If a deployment was made recently, run `./scripts/rollback.sh`.
3. Confirm the repair: `python3 scripts/smoke_test.py`
4. Find users who tried to generate a video, and check their credits.

## UsersActiveButNoVideoRequests

**Critical.** Five or more users signed up or logged in during 3 minutes, but no video request arrived.

1. Open the website and click Generate Video. Look at the Network tab of the browser.
2. If the click fails, do the steps for [FrontendCannotReachApi](#frontendcannotreachapi).
3. If the click works, the traffic can be normal or can be automated sign-ups. Examine the sign-up logs.

Limitation: this alert needs enough users. The probe covers quiet hours.

## NoWorkerAlive

**Critical.** Jobs stay in the queue. Credits stay reserved, but users are not charged.

1. `docker compose ps worker` and `docker compose logs --tail 50 worker`
2. `docker compose up -d worker`
3. Confirm that "Workers alive" on the dashboard is 1 or more. The reconciler recovers the interrupted jobs.

## VideoJobsFailing

**Critical.** More than 20% of at least 5 finished jobs failed in 10 minutes. Failed jobs release their credits automatically.

1. Find the error: `docker compose logs worker | grep job_failed`
2. "Temporary provider error": examine the provider status. Stop the worker if each attempt costs money: `docker compose stop worker`
3. "Rejected the prompt": examine the prompts. One user can cause this.

## QueueWaitTooLong

**Warning.** The oldest job has waited for more than 5 minutes.

1. If no worker is alive, do the steps for [NoWorkerAlive](#noworkeralive).
2. If workers are busy, add workers: `docker compose up -d --no-recreate --scale worker=3 worker`
3. Look for one user with very many jobs.

## CreditMismatch

**Critical.** A balance does not agree with the ledger. This must never happen.

1. Find the user: `docker compose logs reconciler | grep credit_mismatch`
2. Save the ledger rows of this user before you change anything.
3. Correct the balance from the ledger. The ledger is the source of truth.

## ProviderCostWasted

**Warning.** More than ₹200 (simulated) in one hour went to videos that users did not get.

1. Find the attempts: `SELECT * FROM generation_attempts WHERE status <> 'succeeded' AND provider_cost_paise > 0 ORDER BY created_at DESC LIMIT 20;`
2. `abandoned` attempts show that workers crash. Examine the worker logs and memory.

## ApiErrorsHigh

**Critical.** More than 5% of API requests give a server error.

1. `docker compose logs api | grep unhandled_error`
2. If a deployment was made recently, run `./scripts/rollback.sh`.
3. If the error is about the database, do the steps for [DependencyDown](#dependencydown).

## MonitoringTargetDown

**Critical.** Prometheus cannot read the metrics of a service. The service is possibly down.

1. `docker compose ps -a` and `docker compose logs --tail 50 <service>`
2. `docker compose up -d <service>`
3. For the `edge` target, wait one minute first. It repairs itself after a restart of the proxy.

## DependencyDown

**Critical.** Postgres or Redis does not answer.

1. `docker compose ps postgres redis` and read the logs of the service.
2. `docker compose up -d <service>`
3. After a Redis failure, the reconciler adds the queued jobs again. No manual step is necessary.

## AbnormalRequestVolume

**Warning, security.** The edge rejected more than 100 requests in 2 minutes.

1. Find the address: `docker compose logs --no-log-prefix proxy | grep '"status":429' | jq -r .client_ip | sort | uniq -c | sort -rn | head`
2. One address: block it at the edge (Cloudflare, or a `deny` line in `proxy/nginx.conf`).
3. Many addresses: a new feature can cause too many requests, or it is a distributed attack. Compare with the last deployment.

## RepeatedAccessDenied

**Critical, security.** Someone asks for jobs of other users, or for admin functions. The requests failed.

1. Find the user: `docker compose logs --no-log-prefix api | grep access_denied | jq -r '[.user_id, .kind] | @tsv' | sort | uniq -c | sort -rn | head`
2. Save these log lines before you change anything.
3. Cancel all sessions of the user: `UPDATE users SET token_version = token_version + 1 WHERE id = '<user_id>';`
4. Confirm that no request of this user for a foreign job has status 200.

## PasswordGuessing

**Warning, security.** Ten or more failed logins in 5 minutes. After 10 failures, an account is blocked for 15 minutes.

1. Find the address: `docker compose logs --no-log-prefix proxy | grep '/api/login' | grep -E '"status":(401|429)' | jq -r .client_ip | sort | uniq -c | sort -rn | head`
2. Block the address at the edge. Tell the owner of the account if a login was successful after the failures.

## BulkExtraction

**Warning, security.** One user tried to read more than 72 templates in an hour, or a client opened the trap address.

1. Quota: `docker compose logs --no-log-prefix api | grep extraction_blocked`
2. Trap: `docker compose logs --no-log-prefix proxy | grep honeypot`
3. Look for other accounts from the same address. Block the accounts if the pattern is clear.

## AdminActivity

**Information, security.** Someone used an admin function.

1. Read the record: `SELECT a.created_at, u.email, a.action FROM audit_log a JOIN users u ON u.id = a.actor_id ORDER BY a.id DESC LIMIT 10;`
2. Ask that admin if the use was planned. If not, cancel the session and change the password.

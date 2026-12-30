# Incident response runbook

Use this runbook when a security alert fires, a secret leaks, or users report lost credits. For the technical steps of one alert, see [ALERTS.md](ALERTS.md). Run all commands in the repository folder.

**The short version:** give the incident an owner → save the evidence → stop the damage → repair → confirm → tell people.

## Roles

One person can have more than one role. In a small team, the first person who sees the alert is the lead until someone else accepts the role.

| Role | Does |
|---|---|
| Incident lead | Decides, and writes the timeline |
| Engineer | Runs the commands |
| Communicator | Tells users, support, and management |

## 1. Triage (first 10 minutes)

1. Write the time and the first sign in a new incident note. Use UTC or IST for all times, not both.
2. Look at the active alerts: <http://localhost:9093>
3. Look at the dashboard: <http://localhost:3001>
4. Confirm the problem as a user: `python3 scripts/smoke_test.py`
5. Choose the severity:

| Severity | Examples | First answer | Updates |
|---|---|---|---|
| **SEV1** | Data of other users is visible, a secret is public, no user can generate a video | 15 minutes, at any hour | Every 30 minutes |
| **SEV2** | Part of the users is affected, wrong credits, a password attack is in progress | 1 hour | Every 2 hours |
| **SEV3** | An attack was stopped, or a scan found a new vulnerability | Next working day | At the end |

If you are not sure, choose the higher severity.

## 2. Preserve evidence (before you change anything)

```bash
./scripts/collect_evidence.sh "short reason"
```

This saves the logs of all services, active alerts, container versions, the audit log, jobs, and credit entries in `incidents/`, with checksums. **Do this before a rollback or restart**, because Docker deletes the logs of a container that is replaced.

- The folder contains user data. Do not add it to Git, and do not send it to a public place.
- If data is leaving the system at this moment, contain first and save the evidence after.

## 3. Contain

| Situation | Action |
|---|---|
| Bad deployment | `./scripts/rollback.sh` |
| A leaked secret | `./scripts/rotate_secret.sh JWT_SECRET` (also `API_DB_PASSWORD`, `WORKER_DB_PASSWORD`, `REDIS_PASSWORD`, `POSTGRES_PASSWORD`) |
| Stolen user sessions | `./scripts/rotate_secret.sh JWT_SECRET`. All users must log in again |
| Attack from one address | Add `deny <address>;` to `server` in `proxy/nginx.conf`, then deploy |
| The attack continues, or data is visible | `docker compose stop proxy`. The website is offline, but the workers finish the running jobs and the data is safe |
| New jobs cost money and give no result | `docker compose stop worker`. Jobs stay in the queue, and no credit is lost |

To start again after a stop: `docker compose up -d --no-build`. After about one minute, check that all [targets](http://localhost:9090/targets) are up. Two security alerts need the `edge` target.

## 4. Remediate

1. Find the root cause. Follow one affected request: `python3 scripts/trace.py <job ID or request ID>`
2. Write a test that fails because of this problem.
3. Correct the problem, and make sure that the test passes.
4. Let the pipeline check the change. **Do not skip the security gates in an incident.** To save time, roll back first and repair without a rush.

**If a secret was in Git:** rotate it first. A deleted commit does not help, because other people can have a copy already. Then remove the cause.

**If a package has a vulnerability:** update the version in `app/requirements.txt`, and run `./scripts/scan.sh dependencies` and `./scripts/test.sh`.

## 5. Recover

1. Deploy: `./scripts/deploy.sh`
2. Confirm: `python3 scripts/smoke_test.py --full` and `python3 scripts/security_test.py`
3. Check the credits. This query must return no rows:

```bash
docker compose exec -T postgres psql -U studio_owner -d studio -c "
SELECT a.user_id, a.available, a.reserved, l.available AS ledger_available, l.reserved AS ledger_reserved
FROM credit_accounts a JOIN (
  SELECT user_id,
    sum(CASE entry_type WHEN 'grant' THEN amount WHEN 'reserve' THEN -amount WHEN 'release' THEN amount ELSE 0 END) AS available,
    sum(CASE entry_type WHEN 'reserve' THEN amount WHEN 'grant' THEN 0 ELSE -amount END) AS reserved
  FROM credit_ledger GROUP BY user_id) l USING (user_id)
WHERE (a.available, a.reserved) <> (l.available, l.reserved)"
```

4. Watch the dashboard for 30 minutes. Close the incident when no alert is active.

## 6. Communicate

| Who | When | What |
|---|---|---|
| Team | Immediately | Severity, lead, and next update time |
| Support | Within 30 minutes | A text that they can send to users |
| Affected users | When you know what happened, or after 1 hour in a SEV1 | The effect, their credits, and what they must do |
| Management and legal | Immediately, if personal data is possibly visible | Facts only. They decide on reports to authorities and the time limits for them |

Tell only facts that you confirmed. Do not guess the cause, and do not blame a person.

**Example for users:**

> From 10:20 to 14:10, Generate Video did not work. This was our error. If you lost a credit, we will return it by 18:00 today. You do not need to do anything.

**Example for the team:**

> SEV2. Generate Video fails since 10:20. Lead: Asha. We are rolling back now. Next update: 11:00.

## 7. After the incident

Within 5 working days, write a blameless postmortem: timeline, root cause, why we did not see it earlier, and actions with an owner and a date. Add a test or an alert for each cause.

## Tested

The commands in this runbook were tested on versions `v8` and `v9` on 30 December 2026: [evidence](../evidence/task7-runbook-test.txt).

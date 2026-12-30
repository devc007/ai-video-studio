# AI Video Studio

[![CI](https://github.com/devc007/ai-video-studio/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/devc007/ai-video-studio/actions/workflows/ci.yml?query=branch%3Amain)

A small, fictional AI application for the EDXSO DevSecOps assignment. A user pays credits to generate a video. The video provider is simulated: a job waits 30–90 seconds and makes no real video.

> All users, prices, and products here are fictional.

**Status:** All 7 tasks are complete: job queue, credits, infrastructure, deployment, monitoring, load test, postmortem, security, and CI/CD scans. This is a demo. Do not put it on the internet.

## Start

You need Linux, Docker with Compose, Python 3, and OpenSSL.

```bash
./scripts/init-env.sh           # makes .env with random secrets
docker compose up -d --build    # starts everything
```

Open <http://localhost:8080> and create an account with a test email, such as `asha@example.test`. A new account gets 10 credits.

## Where to find each deliverable

| Deliverable | Files |
|---|---|
| 1. Code, worker, queue, infrastructure, CI/CD, scripts | [app/](app), [proxy/](proxy), [docker-compose.yml](docker-compose.yml), [ci.yml](.github/workflows/ci.yml), [scripts/](scripts), [load/](load) |
| 2. Architecture visuals | [System architecture](docs/architecture.png), [trust boundaries](docs/trust-boundaries.png). The editable source is in this file and in [SECURITY.md](docs/SECURITY.md) |
| 3. Monitoring evidence | [Dashboard](evidence/task3-dashboard-alert-firing.png), [alert firing](evidence/task3-alertmanager.png), [detection time](evidence/task3-incident-detection.txt) |
| 4. Security evidence | [Risk assessment](evidence/task6-risk-assessment.png), [findings register](docs/FINDINGS.md), [before](evidence/task6-security-before.txt) and [after](evidence/task6-security-after.txt) |
| 5. Test reports | [Load test](docs/LOAD_TEST.md), [security method and results](docs/FINDINGS.md), [scraping test](evidence/task6-scraping.txt) |
| 6. Incident postmortem | [POSTMORTEM.md](docs/POSTMORTEM.md) |
| 7. Runbooks | [Setup](#start), [deployment and rollback](#deploy-and-roll-back), [incident response](docs/INCIDENT_RESPONSE.md), [alerts](docs/ALERTS.md), [known limitations](#known-limitations) |
| The question on page 5 | [Answer](docs/SECURITY.md#the-question-on-page-5) |
| AI disclosure | [AI_USAGE.md](AI_USAGE.md) |

## Architecture

```mermaid
flowchart LR
  user([Browser]) -->|":8080"| proxy
  subgraph edge[Edge security]
    proxy[Nginx<br/>frontend, rate limits,<br/>block list, trap address]
  end
  proxy -->|/api| api
  subgraph backend[Internal network, no route from outside]
    api[API, FastAPI<br/>login, owner check, bot check] --> pg[(Postgres<br/>jobs, credits,<br/>Row Level Security)]
    api --> redis[(Redis<br/>queue)]
    redis --> worker[Workers, RQ<br/>simulated video]
    worker --> pg
    rec[Reconciler<br/>repairs lost jobs] --> pg
    rec --> redis
  end
  subgraph monitoring[Monitoring network]
    probe[Probe<br/>synthetic user]
    prom[Prometheus] --> am[Alertmanager] --> recv[Alert receiver]
    graf[Grafana] --> prom
  end
  probe --> proxy
  prom -.->|metrics| proxy
  prom -.->|metrics| api
  prom -.->|metrics| rec
  prom -.->|metrics| probe
  subgraph ci[GitHub Actions]
    gates[Tests, secret scan,<br/>dependency scan, image scan,<br/>live test of a temporary copy]
  end
  gates -->|passed| deploy[Operator runs deploy.sh<br/>smoke test, auto-restore]
  deploy -.->|new version| proxy
```

Picture: [architecture.png](docs/architecture.png). The trust boundaries are in [docs/SECURITY.md](docs/SECURITY.md#trust-boundaries) ([picture](docs/trust-boundaries.png)).

Users can reach only the proxy. Grafana, Prometheus, and Alertmanager have ports for the operator. All ports are open on `127.0.0.1` only.

Postgres is the source of truth. Redis only tells a worker which job to examine. If Redis loses a message, the job is still in Postgres and the reconciler adds it to the queue again.

## API

| Request | Result |
|---|---|
| `GET /api/challenge` | Bot check task for a sign-up |
| `POST /api/signup`, `/api/login`, `/api/logout` | Starts or stops a session (HttpOnly cookie) |
| `GET /api/me` | Email, available credits, reserved credits |
| `POST /api/generate` | Returns `202` and a job ID. Needs an `Idempotency-Key` header |
| `GET /api/jobs/{id}` | Job status. Another user's job gives `404` |
| `GET /api/jobs/{id}/video` | The simulated video, for the owner only |
| `GET /api/jobs` | The 20 newest jobs of the user |
| `GET /api/templates?page=1` | Template gallery, with a quota for each user |
| `GET /api/admin/overview` | Numbers for the admin role. Each use is recorded |
| `GET /api/healthz`, `/api/readyz` | Process health, database health |

## Credit rules

| Event | Available | Reserved | Ledger entry |
|---|---|---|---|
| Job created | −1 | +1 | `reserve` |
| Job succeeded | – | −1 | `charge` |
| Job failed | +1 | −1 | `release` |
| Retry or crash recovery | – | – | none |

- The job, the reservation, and the ledger entry are in one database transaction.
- The same `Idempotency-Key` always returns the same job. A double click cannot pay twice.
- A unique database index permits one `charge` **or** one `release` for each job. This stops a double charge even if the code has a bug.
- The balance has a `CHECK (available >= 0)` rule.

### Failed and abandoned jobs

| Problem | What happens |
|---|---|
| Temporary provider error | Maximum 3 attempts, with a delay of 10 and then 20 seconds |
| Permanent error, such as a rejected prompt | The job fails immediately, and the credit is released |
| Worker crash | No heartbeat for 30 seconds. The reconciler gives the job back to the queue |
| Job that crashes the worker again and again | After 3 recoveries the job fails, and the credit is released |
| Redis is down or loses data | The reconciler adds the queued jobs again |
| An old worker returns after a pause | Its lease token is not valid, so it cannot change the job |

The reconciler runs every 10 seconds. It also compares each balance with the ledger and logs `credit_mismatch` if they do not agree.

### Company cost

User credits and provider cost are different. The `generation_attempts` table records each provider call and its simulated cost. After a crash, the worker continues with the saved provider job ID. It does not buy the same video again.

## Deploy and roll back

```bash
./scripts/deploy.sh             # build, start, smoke test
./scripts/rollback.sh           # return to the previous version
./scripts/rollback.sh <version> # return to a specific version
```

- Each build has its own image tag. The frontend and the API always have the same version.
- The smoke test takes the API address from the live frontend file, creates an account, and creates a real job. This finds a frontend that calls `http://localhost:8000/api`.
- If the smoke test fails, `deploy.sh` restores the old version automatically.
- Rollback does not change the database. Each migration must therefore work with the previous version of the code. Add new columns first, and remove old columns in a later release.
- A deployment stops running workers. The reconciler continues their jobs on the new worker.

## Security

- [docs/SECURITY.md](docs/SECURITY.md): trust boundaries, attack surface, database permissions, edge controls, and the answer to the question on page 5
- [docs/FINDINGS.md](docs/FINDINGS.md): 24 findings with severity, evidence, fix, owner, and retest result

| | Before (`v5`) | After (`v7`) |
|---|---|---|
| Security test | 6 pass, 13 fail | 22 pass, 0 fail |
| Critical and high findings | 7 | 1 (open: automatic sign-ups need email confirmation) |

The load test then found one more critical problem in `v7` (F19). It is fixed in `v8`, and all 22 checks passed again.

```bash
python3 scripts/security_test.py    # 22 checks
python3 scripts/scrape_test.py      # copies our own demo content, controls off and on
```

## Load test

50 users at the same time, on one laptop. Full report: [docs/LOAD_TEST.md](docs/LOAD_TEST.md)

| | Before (`v7`, 1 worker) | After (`v8`, 25 workers) |
|---|---|---|
| Successful logins | 0 of 50 | 50 of 50 |
| Videos finished in 180 seconds | 3 of 50 (rate limits off) | 50 of 50 |
| API restarts | 1 | 0 |

Login broke first: many password checks at the same time used all API memory. The normal demo uses 2 workers.

## CI/CD and incident response

[GitHub Actions](.github/workflows/ci.yml) runs these checks on each push, each pull request, and every Monday:

| Blocks | Only warns |
|---|---|
| Secret in any commit, vulnerable Python package, failed test, failed live security test | – |
| High or critical vulnerability in our images, if a corrected version exists | The same without a corrected version |
| High or critical mistake in a Dockerfile | Low or medium mistake |
| – | Vulnerabilities in third-party images |

- [docs/DEVSECOPS.md](docs/DEVSECOPS.md): the reasons, exceptions, and how the pipeline protects itself
- [docs/INCIDENT_RESPONSE.md](docs/INCIDENT_RESPONSE.md): runbook for triage, containment, evidence, repair, recovery, and communication
- [docs/POSTMORTEM.md](docs/POSTMORTEM.md): blameless postmortem of the fictional incident, with a tested refund plan

```bash
./scripts/scan.sh secrets                        # also: dependencies, config, images, third-party
./scripts/collect_evidence.sh "short reason"     # save the logs before a rollback
./scripts/rotate_secret.sh JWT_SECRET            # replace a leaked secret
```

## Monitoring

| Tool | Address | Login |
|---|---|---|
| Grafana dashboard | <http://localhost:3001> | `admin`, and `GRAFANA_PASSWORD` from `.env` |
| Prometheus | <http://localhost:9090/alerts> | none, local port only |
| Alertmanager | <http://localhost:9093> | none, local port only |

The dashboard shows request rate, error rate, response time, queue length, finished and failed jobs, live workers, credit mismatches, and provider cost.

There are 15 alerts, and 5 of them are for security. Each one has steps in [docs/ALERTS.md](docs/ALERTS.md). Two of them find the fictional incident in different ways:

| Alert | Method | Measured time |
|---|---|---|
| `FrontendCannotReachApi` | A probe reads the live page every 30 seconds and calls the API address in it | 96 s |
| `UsersActiveButNoVideoRequests` | Users sign up or log in, but no video request arrives | 196 s (243 s in an earlier run) |

An API error alert cannot find this incident, because the failed requests never reach the API.

All services write JSON logs. The proxy makes a request ID, and the job keeps it. To follow one user journey through all services:

```bash
python3 scripts/trace.py <job ID or request ID>
```

## Configuration

`scripts/init-env.sh` makes `.env` from [.env.example](.env.example). Git ignores `.env`.

| Variable | Purpose |
|---|---|
| `POSTGRES_PASSWORD` | Secret. Database owner, used only by migrations |
| `API_DB_PASSWORD` | Secret. Database login of the API, limited to the rows of the current user |
| `WORKER_DB_PASSWORD` | Secret. Database login of the worker and reconciler |
| `REDIS_PASSWORD` | Secret. Queue |
| `JWT_SECRET` | Secret. Signs the user sessions |
| `GRAFANA_PASSWORD` | Secret. Grafana `admin` user. Used only when Grafana starts for the first time |
| `GRAFANA_PORT` | Local port, default 3001 |
| `APP_VERSION` | Active image tag. The scripts change it |
| `HTTP_PORT` | Local port, default 8080 |
| `COOKIE_SECURE` | Set to `true` with HTTPS |
| `SIGNUP_CREDITS`, `JOB_COST` | Credits for a new account, price of a job |
| `WORKER_REPLICAS` | Number of workers, default 2. One worker makes one video at a time |
| `HASH_PARALLEL`, `HASH_WAIT_SECONDS` | Password checks at the same time, and the longest wait |
| `MAX_ATTEMPTS`, `MAX_RECOVERIES`, `STALE_SECONDS` | Retry and recovery limits |
| `EDGE_LIMITS`, `TEMPLATES_PER_HOUR`, `SIGNUP_POW_BITS`, `LOGIN_FAILURES_MAX` | Abuse controls |
| `SIM_MIN_SECONDS`, `SIM_MAX_SECONDS`, `SIM_FAILURE_PERCENT` | Simulated provider |
| `SIM_TEST_PROMPTS` | Lets a prompt with `[fail]`, `[flaky]`, or `[invalid]` simulate an error |

## Tests

```bash
./scripts/test.sh                       # automatic tests, separate temporary database
./scripts/test_alerts.sh                # alert rule tests
./scripts/test_refund.sh                # refund script of the postmortem, temporary database
python3 scripts/incident_demo.py        # repeats the incident, about 5 minutes
python3 scripts/smoke_test.py --full    # live test, waits for one complete job
```

## Evidence

Measured on 29 and 30 December 2026 on one Ubuntu 24.04 laptop (12 CPU threads, 14 GB memory).

| File | Shows |
|---|---|
| [final-check.txt](evidence/final-check.txt) | A new clone started, deployed, and tested. The incident detected again on `v11` |
| [task1-automatic-tests.txt](evidence/task1-automatic-tests.txt) | 45 tests: credits, retries, crash recovery, access, monitoring, security |
| [task1-live-verification.txt](evidence/task1-live-verification.txt) | All workers killed during real jobs, then recovery, credits, and a log trace. Repeat it with `python3 scripts/verify_live.py` |
| [task2-deploy-rollback.txt](evidence/task2-deploy-rollback.txt) | Good deployment, a planned bad frontend that the smoke test stops, and a manual rollback |
| [task6-security-before.txt](evidence/task6-security-before.txt), [after](evidence/task6-security-after.txt) | The same 22 security checks before and after the fixes |
| [task6-scraping.txt](evidence/task6-scraping.txt) | Controlled scraping test |
| [task6-risk-assessment.png](evidence/task6-risk-assessment.png) | Visual risk assessment |
| [task6-security-alerts.txt](evidence/task6-security-alerts.txt) | The five security alerts in planned tests |
| [task6-two-step-release.txt](evidence/task6-two-step-release.txt) | Database permission change in two steps, with a rollback check |
| [task3-dashboard-alert-firing.png](evidence/task3-dashboard-alert-firing.png) | Live dashboard during the repeated incident |
| [task3-alertmanager.png](evidence/task3-alertmanager.png) | The same alert in Alertmanager |
| [task3-incident-detection.txt](evidence/task3-incident-detection.txt) | Measured detection times. `QueueWaitTooLong` is there because of an earlier planned worker stop |
| [task3-other-alerts.txt](evidence/task3-other-alerts.txt) | `NoWorkerAlive` and `VideoJobsFailing` in planned tests |
| [task3-trace.txt](evidence/task3-trace.txt) | One failed job, followed through the proxy, API, and worker |
| [task4-chart.png](evidence/task4-chart.png) | Load test, before and after |
| [run 1](evidence/task4-1-v7-as-is.json), [run 2](evidence/task4-2-v7-no-edge-limits.json), [run 3](evidence/task4-3-v8-25-workers.json) | Raw data of the load test |
| [task4-security-retest.txt](evidence/task4-security-retest.txt), [shared address](evidence/task4-shared-address.txt) | Security checks again on `v8`, and the limit for one address |
| [task5-refund-test.txt](evidence/task5-refund-test.txt) | Refund script with 312 failed generations: dry run, real run, second run |
| [task7-pipeline.txt](evidence/task7-pipeline.txt) | Security gates: result for this project, planted problems, and two real updates that they blocked |
| [task7-runbook-test.txt](evidence/task7-runbook-test.txt) | Commands of the incident runbook, tested on the live stack |
| [task1-web-page.png](evidence/task1-web-page.png) | The web page |

## Known limitations

- The smoke test runs after the new version is live. In the evidence, users could get the bad frontend for less than one minute. A test before the switch (blue-green deployment) would prevent this.
- Alerts go to a local log, not to a person. Production needs Slack, email, or a pager.
- Monitoring runs on the same machine as the app. If the machine stops, no alert is sent. An external uptime check would find this.
- There is no central log storage. Docker deletes the logs of a container when a deployment replaces it, so `trace.py` finds only newer entries. Loki would solve this.
- The probe checks the API address, but it is not a full browser. It does not find an error in other JavaScript code.
- Everything runs on one machine. There is no high availability and no database backup.
- One worker processes one job at a time. Set `WORKER_REPLICAS` for more. The number does not follow the queue length automatically.
- A crash in the short time between the provider call and the save of its ID can cause one more paid call. A real provider must receive the attempt ID as its idempotency key.
- There is no HTTPS on the local setup. Email addresses are not verified.
- Only our own images are free of known correctable vulnerabilities. The images of Grafana, Prometheus, Alertmanager, Postgres, and Redis need updates (F23).
- The edge is Nginx and not Cloudflare, because the demo has no public domain. [SECURITY.md](docs/SECURITY.md) contains the equivalent Cloudflare rules.
- Secrets are environment variables in `.env`. A production system must use a secrets manager.

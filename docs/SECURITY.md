# Application security and IP protection

Scope: this repository, on one local machine, with fictional users. No other system was tested.

Related files: [findings register](FINDINGS.md) · [alert runbook](ALERTS.md) · [test before](../evidence/task6-security-before.txt) · [test after](../evidence/task6-security-after.txt) · [scraping test](../evidence/task6-scraping.txt)

## Trust boundaries

```mermaid
flowchart LR
  subgraph T0[Not trusted: internet]
    U([User]) & B([Bot or AI agent])
  end
  subgraph T1[Edge: Nginx, public port]
    W[Block list<br/>Rate limits<br/>Trap address]
  end
  subgraph T2[Application: private network]
    A[API<br/>login, owner check,<br/>bot check, quota]
    Q[(Redis<br/>password)]
    K[Worker<br/>function allow-list]
  end
  subgraph T3[Data: strongest rules]
    P[(Postgres<br/>Row Level Security)]
    V[(Video files)]
  end
  subgraph T4[Operator: local ports only]
    G[Grafana, Prometheus,<br/>Alertmanager]
  end
  U & B -->|"① HTTP"| W -->|"② allowed requests"| A
  A -->|"③ login studio_api:<br/>rows of one user"| P
  A -->|"④ job ID only"| Q --> K
  K -->|"⑤ login studio_worker:<br/>no users table"| P
  K -->|write| V
  A -->|"read only, owner check"| V
  G -.->|metrics| T2
```

Picture: [trust-boundaries.png](trust-boundaries.png)

| Boundary | Threat | Control |
|---|---|---|
| ① Internet to edge | Flood, scanners, scrapers | Rate limits, block list, request size and time limits |
| ② Edge to API | Stolen or forged session, guessed IDs, false input | Signed session that logout cancels, owner check, input rules |
| ③ API to database | A code error or SQL injection shows data of other users | Row Level Security, column permissions, no users table |
| ④ API to queue to worker | A false queue message runs other code | JSON messages, one permitted function, no callbacks |
| ⑤ Worker to database | A compromised worker reads passwords | No permission on `users` |

## Attack surface

| Item | Entry points | Who can use it |
|---|---|---|
| Domain | One site, `localhost:8080` in this demo | Everyone |
| Static files | `/`, `/app.js`, `/style.css`, `/robots.txt` | Everyone |
| Public API | `GET /api/challenge`, `POST /api/signup`, `POST /api/login`, `GET /api/healthz`, `/api/readyz` | Everyone |
| User API | `/api/me`, `/api/generate`, `/api/jobs`, `/api/jobs/{id}`, `/api/jobs/{id}/video`, `/api/templates`, `/api/logout` | Logged-in user, own data only |
| Admin API | `GET /api/admin/overview` | `admin` role, each use is recorded |
| Roles | `user`, `admin` | An admin is made only with `scripts/make_admin.sh` on the server |
| Data stores | Postgres, Redis | Private network, separate passwords |
| File storage | `videos` volume | Worker writes, API reads. No direct address |
| Third parties | Video provider (simulated, no network call) | Worker only |
| Operator tools | Grafana 3001, Prometheus 9090, Alertmanager 9093 | This machine only |

## What the browser can see

Everything in the browser is public. A minified file is not a protection.

| Public by design | Secret, server only |
|---|---|
| API path `/api` | `JWT_SECRET`, database, Redis, and Grafana passwords |
| Price of one video | Internal prompts of the templates |
| Template name, category, description | Provider job ID and provider cost |
| Own job status and own credits | Internal host names and ports |

Tests `E1` and `E2` search the frontend files and API replies for keys, internal addresses, and internal field names.

The internal prompts have three layers of protection: the API code does not select them, the API database login has no permission on that column, and the logs do not contain them.

## Database permissions

| Login | Used by | Can | Cannot |
|---|---|---|---|
| `studio_owner` | Migrations only | Everything | – |
| `studio_api` | API | Read and create rows of the current user. Move credits from available to reserved | See other users, read `users`, read internal prompts, add credits, change jobs |
| `studio_worker` | Worker, reconciler | Read and change all jobs and credits | Read `users`, delete rows, use the login functions |
| `studio_app` | Nothing (old login) | – | Log in |

**Limit of this design:** the API tells the database who the user is. Row Level Security stops an error in one query, but not an attacker who controls the full API process. See `F18` in the register.

The API uses five database functions for sign-up, login, session, logout, and the admin overview. Each function returns only the necessary columns.

Supabase is not used. Its Row Level Security is the same Postgres feature. This project sets `app.user_id` for each transaction, and Supabase uses `auth.uid()`.

## Edge and bot controls

| Control | Setting |
|---|---|
| Rate limit for one session (or for one address without a session) | 10 requests per second, with a reserve of 40 |
| Rate limit for one address, all sessions together | 50 requests per second, with a reserve of 200 |
| Login and sign-up limit for one address | 60 requests per minute, with a reserve of 100 |
| Password checks at the same time | 4. Others wait up to 10 seconds, then get `503` |
| Password guessing | 10 wrong passwords block one account for 15 minutes |
| Sign-up bot check | A small calculation (proof of work). Each task works once |
| Template quota | 72 different templates for each user in one hour |
| Block list | Declared scrapers, AI crawlers, attack tools, and simple attack patterns |
| Trap address | `robots.txt` forbids it, so each visit is suspicious |

The limits for one address are higher since `v8`, because the [load test](LOAD_TEST.md) showed that 50 users behind one address blocked each other. All 22 security checks passed again on `v8` ([evidence](../evidence/task4-security-retest.txt)).

### Measured scraping test

120 fictional templates, `scripts/scrape_test.py`, version `v7`:

| Client | Controls off | Controls on |
|---|---|---|
| Says it is Scrapy | 0 of 120 (the block list is always on) | 0 of 120 |
| Says it is Chrome, one account | 120 of 120 in 0.1 s | 72 of 120, then `429` |
| Flood of 400 API requests | 400 answered | 37 answered, 363 rejected |
| Says it is Chrome, two accounts | 120 of 120 | **120 of 120** |

The `BulkExtraction` alert arrived in less than 1 minute.

### What these controls can stop

- Simple floods, scanners, and bots that tell their name.
- Fast copy of the gallery with one account.
- Password guessing for one account from many addresses.

### What they cannot stop

- **A slow bot with many accounts.** Our own test copied all 120 templates with two accounts. The controls make this slower and visible, but not impossible.
- **A bot that uses a real browser.** It solves the bot check as a user does.
- **A large distributed attack.** Nginx has one address and one machine. Cloudflare can absorb such traffic before it arrives.
- **A user who copies what the screen shows.** The only full protection is to keep valuable data on the server.

### Why Nginx and not Cloudflare

Cloudflare needs a public domain, and this demo has none. In production, put Cloudflare in front with this setup:

1. WAF managed rules: on.
2. Rate limit rule: `/api/login` and `/api/signup`, 10 requests per minute for each address.
3. Turnstile in place of the proof of work on the sign-up page.
4. Bot Fight Mode: on, and the AI crawler block: on.
5. Permit traffic to Nginx only from Cloudflare, and read the client address from `CF-Connecting-IP`. Without this step, all users share the same rate limit.

These Cloudflare settings are a plan. They were not tested here.

## The question on page 5

> If an AI browser agent or an unauthorized user interacts with a web application, how would you determine what they can see, what they can access, what they can extract and what controls would reduce that risk?

An AI browser agent is a user with more speed and patience. It has the same rights as the session that it uses. Thus I test the application with that session, not with the user interface.

| Question | Method | Result here |
|---|---|---|
| What can they **see**? | Read all files, network replies, and headers that the browser gets. Search them for secrets and internal names | `E1`–`E6`: only public data |
| What can they **access**? | Make a table of all routes and roles. Call each route with no login, a different user, a normal user, and an admin. Then do the same directly in the database | `A1`–`A5`, `D1`–`D5`, `Q2`: own data only |
| What can they **extract**? | Copy our own content with a script, and count the items and the time | Scraping test: see the numbers before and after |
| Which controls **reduce** it? | Use the controls in this order | See below |

1. **Do not send it.** Data that never leaves the server cannot be extracted. This is the only complete control.
2. **Check each object** in the API and again in the database.
3. **Limit speed and quantity** for each address and each account.
4. **Detect**: alerts for guessed IDs, high request volume, bulk reads, and the trap address.
5. **Respond**: cancel the session, block the account, and keep the logs.

One more risk is special to AI agents: a page can contain hidden instructions for the agent of a user (prompt injection). Our pages show user text only to the same user, and only as text. A future feature that shows content from other users must examine this risk again.

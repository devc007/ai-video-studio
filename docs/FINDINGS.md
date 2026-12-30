# Findings register

- **Method:** `scripts/security_test.py` on version `v5` (before) and `v7` (after), and `scripts/scrape_test.py` on `v7` with the controls off and on. All tests ran on this machine, against this application, with fictional users.
- **Score:** likelihood (1–5) × impact (1–5). Critical ≥ 15, High 10–14, Medium 5–9, Low ≤ 4. The scores are my judgement, not a measurement.
- **Evidence:** [before](../evidence/task6-security-before.txt), [after](../evidence/task6-security-after.txt), [scraping](../evidence/task6-scraping.txt). `A4`, `D1`, and similar codes are the test numbers.
- **Owners** are roles in a fictional team.

![Risk assessment](../evidence/task6-risk-assessment.png)

## Fixed or reduced

| ID | Finding | Asset | Severity before → after | Business impact | Fix | Owner | Retest |
|---|---|---|---|---|---|---|---|
| F01 | The API database login could read the jobs of all users. `D1`, `D2` | Database | High 10 → Medium 5 | One code error shows the product plans of all customers | Row Level Security, one login for each service | Backend | Visible jobs without a user: 26 → 0 |
| F02 | The API and worker logins could read all password hashes. `D3`, `D4` | Database | High 10 → Low 4 | All accounts are at risk after one SQL injection | No permission on `users`. Login functions return one account only | Backend | 154 hashes → `permission denied` |
| F03 | A queue message could make the worker run any Python function. `Q1` | Worker | High 10 → Medium 5 | Control of the API or Redis gives control of the worker | The worker accepts one function and no callbacks | Backend | `platform.node` ran → refused and logged |
| F04 | No limit on password guessing. `L4` | Accounts | Critical 16 → Medium 8 | Stolen accounts and credits | Account block after 10 failures, edge limit, alert | Security | 30 of 30 attempts → 10 |
| F05 | No request limit. `L3` | API | High 12 → Medium 6 | One client can slow the service for all | Edge rate limit, alert | DevOps | 300 of 300 answered → 31 |
| F06 | Automatic sign-ups get unlimited free credits. `L1` | Credits | Critical 16 → **High 12, open** | Each free video costs the company money (₹40 in this simulation) | Bot check and edge limit. **Still necessary: email confirmation** | Product | Sign-up without the bot check: 201 → 422 |
| F07 | A copied session worked after logout. `A4` | Sessions | Medium 8 → Low 4 | A stolen session stays useful for 8 hours | Logout cancels all sessions of the user | Backend | 200 → 401 |
| F08 | One account could copy the full template gallery in 0.1 s | Templates | High 12 → **Medium 9, open** | A competitor copies the catalogue | Quota for each user, trap address, alert. Internal prompts never leave the server | Product | 120 of 120 → 72. Two accounts still copy 120 |
| F09 | Unknown paths, such as `/.env`, returned 200. `E4` | Edge | Low 3 → Low 1 | Hides real errors and invites scanners | Return 404 | DevOps | 200 → 404 |
| F10 | Validation errors repeated the password. `E3` | API | Low 4 → Low 2 | A password can go into browser tools or logs | Own error format | Backend | Not in the reply |
| F11 | Private API replies had no cache rule. `E5` | API | Low 4 → Low 2 | A shared computer can keep private data | `Cache-Control: no-store` | Backend | Header is present |
| F12 | Declared scrapers and attack tools were served. `L2` | Edge | Low 4 → Low 2 | Free copies for AI crawlers | Block list | DevOps | 200 → 403 |
| F19 | About 16 logins at the same time used all API memory and stopped the API. Anyone could cause this without an account. Found by the [load test](LOAD_TEST.md) | API | Critical 16 → Low 4 | No user can log in or use the site | Maximum 4 password checks at the same time | Backend | 50 logins: 0 successful → 50, and no restart |
| F20 | All users behind one address shared one rate limit | Edge | Medium 9 → Low 4 | A school blocks itself | One limit for each session, and a higher limit for the address | DevOps | 50 users: 1043 of 1500 page refreshes rejected → 0 |
| F21 | After a restart of the proxy, the edge metrics did not return. Found by the [runbook test](../evidence/task7-runbook-test.txt) | Monitoring | Medium 6 → Low 2 | Two security alerts are blind until a person restarts the service | The service sees the silence and restarts in the new network | DevOps | Returned after 49 s without help (`v9`) |
| F22 | The proxy image had 39 high or critical scan results (5 critical) with a corrected version. Found by the [image scan](../evidence/task7-pipeline.txt) | Edge | High 10 → Low 4 | A known attack could work on the only public service | Security updates in the build, newer Nginx, four unused modules removed | DevOps | 39 → 0 (`v11`), and the pipeline blocks new ones |

F19 and F20 were found on `v7` and fixed in `v8`. The other fixes passed again on `v8` ([retest](../evidence/task4-security-retest.txt)).

F08 was measured on `v7` with the controls off, because the gallery is new in `v6`.

## Open and accepted for this demo

| ID | Finding | Severity | Why it is open | Next step | Owner |
|---|---|---|---|---|---|
| F13 | Sign-up tells if an email has an account (`409`) | Medium 6 | A neutral answer needs email confirmation | Fix together with F06 | Product |
| F14 | No HTTPS, and `COOKIE_SECURE=false` | Medium 8 | Local demo without a domain | **Must be fixed before production** | DevOps |
| F15 | Prometheus and Alertmanager have no login | Low 3 | Their ports are open on this machine only | Put them behind a login in production | DevOps |
| F16 | Test words such as `[fail]` work for all users | Low 2 | Necessary for the demo and the evidence | Set `SIM_TEST_PROMPTS=false` in production | DevOps |
| F17 | An attacker can block an account with 10 wrong passwords | Low 4 | New risk, caused by the fix for F04 | Add a second check in place of the block | Security |
| F18 | The API tells the database who the user is | Medium 5 | An attacker with full control of the API can select any user | Limit API access, monitor `RepeatedAccessDenied` | Security |
| F23 | The images of Grafana, Prometheus, Alertmanager, Postgres, and Redis have known vulnerabilities (Grafana 9 critical, Prometheus 3, Alertmanager 1, Postgres 1, Redis 0) | Medium 6 | They have no public port. The critical one in Postgres is in the helper `gosu`, not in the database | Install newer versions in 7 days, and test the dashboard after it. Before that, do not give these ports to other machines | DevOps |
| F24 | Our app image has 16 high vulnerabilities in Debian packages without a corrected version | Low 4 | No fix exists | The weekly scan blocks when a fix exists | DevOps |

## Tests that passed before any change

`A1` other user's job, `A2` login necessary, `A3` forged sessions, `E1` frontend files, `E2` API replies, `E6` open ports.

# Load test: 50 users at the same time

**Result:** With `v7`, no user could log in, and 3 of 50 users had a video after 3 minutes. With `v8` and 25 workers, all 50 users logged in and all 50 had a video after 174 seconds.

![Before and after](../evidence/task4-chart.png)

## Test

[load/users.js](../load/users.js) (k6) does the user journey. [load/run.py](../load/run.py) starts a separate copy of the application with its own database, runs k6, and removes the copy.

1. 50 users log in at the same time.
2. At second 15, all 50 users click **Generate Video** at the same time.
3. Each page reads the credits and the job list every 3 seconds, as the real frontend does.
4. After the measurement window, each user creates 9 more jobs without a pause (450 requests).

Each step has its own numbers, because a fast page refresh can hide a slow login in one average. The accounts and first sessions exist before the test. Thus a failed login does not stop the later steps.

| Run | Version | Workers | Edge rate limits | Window | Purpose |
|---|---|---|---|---|---|
| 1 | `v7` | 1 | On | 45 s | The application as it was |
| 2 | `v7` | 1 | Off | 180 s | What breaks behind the rate limits |
| 3 | `v8` | 25 | On | 180 s | After the changes |

## Environment

| Item | Value |
|---|---|
| Computer | One laptop: AMD Ryzen 5 5500U, 12 CPU threads, 14.96 GiB memory |
| Software | Ubuntu 24.04, Linux 7.0.0-44, Docker 29.1.3, k6 2.4.0, PostgreSQL 17, Redis 7 |
| API | One container, one process, memory limit 1 GiB |
| Video provider | Simulated, 30–90 seconds for each job, no planned failures |
| Date | 30 December 2026 |

k6, the application, and the normal demo stack shared this laptop. There was no real network between the users and the application.

## Results

| Measurement | Run 1: `v7` | Run 2: `v7`, limits off | Run 3: `v8` |
|---|---|---|---|
| Successful logins | 0 of 50 (34 × 429, 16 × 502) | 0 of 50 (50 × 502) | **50 of 50** |
| Login time, median / p95 | – | – | 1.77 s / 3.22 s |
| First jobs accepted | 41 of 50 | 50 of 50 | **50 of 50** |
| Create time, median / p95 | 284 / 421 ms | 321 / 432 ms | 510 / 716 ms |
| Page refresh accepted | 457 of 1500 | 5852 of 5852 | **3134 of 3134** |
| Page refresh time, median / p95 | 1 / 62 ms, most were rejected | 11 / 28 ms | 9 / 58 ms |
| 450 more jobs accepted | 46 | 450 | **450** |
| Time for these, median / p95 | – | 423 / 454 ms | 694 / 1217 ms |
| Videos finished in the window | 0 in 45 s | 3 in 180 s | **50 in 180 s** |
| Throughput | – | 1 video per minute | 16.7 videos per minute |
| Longest queue, first 50 jobs | 40 | 49 | 25 |
| Longest wait for a worker | More than 45 s | More than 180 s | 90 s |
| API restarts | 1 | 1 | **0** |
| Credit mismatches | 0 | 0 | 0 |

p95 means that 95% of the requests were faster than this value. Run 3 has fewer page refreshes than run 2, because a page stops its refresh when its video is ready.

The queue lost no job and no credit in any run.

## What broke first

**1. Login, in the first second.** Two causes were hidden behind each other:

- *Rate limit for each address.* All 50 users had one address, as in a school or an office. Nginx permitted about 16 logins and rejected 34 with `429`.
- *Memory.* Each password check uses 64 MiB, on purpose, to make password guessing expensive. The 16 permitted logins ran at the same time and needed about 1 GiB. The Linux kernel stopped the API process at its limit (`Memory cgroup out of memory: Killed process (python) anon-rss:1042312kB`), and users got `502`.

Run 2 shows why a higher rate limit alone is wrong: with the limits off, all 50 logins failed.

**2. Page refresh.** 50 pages send about 33 requests per second, and the limit was 10 per second for one address. 70% were rejected.

**3. The queue.** One worker makes one video at a time. After 180 seconds, 46 of 50 jobs had not started. The API was healthy, but users waited.

## Changes in `v8`

| Problem | Change | Why |
|---|---|---|
| Memory | A maximum of 4 password checks at the same time. Others wait up to 10 seconds, then get `503` | 48 checks took 2.43 s with 4 threads and 2.42 s with 16 threads. More threads use memory but save no time |
| Shared address | Logged-in users have their own limit (10 requests per second). The address limit is higher (50 per second) | One school does not block itself, and one bot with many invented sessions still has a limit: [765 of 1000 requests were stopped](../evidence/task4-shared-address.txt) |
| Login limit | 60 per minute for one address, with a reserve of 100 (before: 30, reserve 15) | One class can log in together |
| Queue | `WORKER_REPLICAS` sets the number of workers | More workers are the only way to shorten this queue |

**Cost of these changes:**

- A login waits longer in a rush: up to 3.3 seconds in this test.
- One address can now try more passwords for *different* accounts. The block after 10 failures protects one account, and the `PasswordGuessing` alert shows a larger attack.
- Creating a job was slower in run 3 than in run 2 (510 ms and 321 ms). The probable cause is that 25 workers start jobs on the same laptop at that moment. I did not measure this separately.

## How many workers are necessary?

Workers = new jobs per second × average job time.

The average simulated job takes 60 seconds. One worker makes about one video per minute, so 25 workers make about 25 per minute when the queue is full. For 50 users who click together, 25 workers need two rounds: a maximum of about 180 seconds. 50 workers would need one round, 90 seconds.

The normal demo uses 2 workers. **With 2 workers, 50 jobs need about 25 minutes** (calculated, not measured). In production, the number of workers must follow the queue length, up to the limit of the video provider and the budget.

## Limits of this test

- Each run was done once. Small differences between runs have no meaning.
- Run 3 changes the code and the number of workers together. The login result comes from the code. The queue result comes from the workers.
- All results are for this laptop and a simulated provider. They are not a promise for production.
- 50 open pages send about 33 requests per second, and the limit for one address is 50. Thus about 75 users behind one address would meet the limit (calculated). A slower page refresh, or a higher limit for a known school, is the next step.
- The test did not find the maximum number of users. It proves 50, not more.

## Repeat the test

```bash
python3 load/run.py my-test --version v8 --workers 25 --window 180
```

25 workers need about 1 GB of free memory (about 35 MiB for each idle worker). The images of this version must exist. Raw data: [run 1](../evidence/task4-1-v7-as-is.json), [run 2](../evidence/task4-2-v7-no-edge-limits.json), [run 3](../evidence/task4-3-v8-25-workers.json).

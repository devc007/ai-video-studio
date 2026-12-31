# Postmortem: Generate Video failed for 3 hours 50 minutes

| | |
|---|---|
| **Status** | Service restored. Refunds are open |
| **Severity** | SEV1: no user could generate a video |
| **Failure** | A Friday, 10:20–14:10 IST |
| **Written by** | Devesh, as incident lead (fictional incident of the assignment) |

This postmortem is blameless. The people did what the process permitted. We look for the parts of the system that made this error easy to make and difficult to see.

## Summary

At 10:05, a new frontend version was deployed by hand. It called `http://localhost:8000/api`, an address that exists only on a developer's computer. From 10:20, each click on **Generate Video** failed, but the system still deducted a credit. Sign-ups worked, so the service looked healthy. No alert fired. A customer told us by WhatsApp at 12:40. We restored the old version by hand at 14:10. In total, 312 generations failed, and their credits are not refunded yet.

## Impact

- **Users:** 312 failed generations. We know the number of failures, but not the number of users. One user can have many failures.
- **Credits:** each failed click cost the user a credit for nothing. This is the most serious effect, because it damages trust.
- **Business:** new users signed up and had a broken product as their first experience.
- **Not affected, as far as we know:** sign-up, login, and stored data. We have no sign that data was exposed.

## Timeline (IST)

| Time | Event | Time since the first failure |
|---|---|---|
| 10:05 | New frontend deployed by hand | – |
| 10:20 | Each Generate Video click fails. Sign-ups continue, credits are deducted | 0 |
| 12:40 | First complaint, by WhatsApp | 2 h 20 min |
| 13:30 | A developer finds the wrong API address | 3 h 10 min |
| 14:10 | Old version restored by hand | 3 h 50 min |

**Where the time went:** 61% to notice the problem (140 minutes), 22% to find the cause (50 minutes), and 17% to restore the old version (40 minutes). Better detection helps the most.

## Root cause

**The failure:** the build put a development address into the production frontend, and nothing between the build and the users checked it. In a user's browser, `localhost` is the user's own computer. The requests never reached our API.

**The lost credits have a second, separate cause.** The API never got these requests, so it cannot have deducted the credits. Something else did this before the generation started. We assume that the frontend tells the credit service directly. The incident record does not show this, so the team must confirm it. The design fault is the same in each case: *deduct a credit* and *create a job* were two separate steps, and nothing corrected the first when the second failed.

**What made it worse:**

- The deployment was manual, with no test after it.
- The API address was a build setting, so the tested version and the live version could be different.
- There was no rollback command. The restore needed 40 minutes after the cause was known.

The Friday is not a cause. A safe deployment is safe on each day.

## Detection gap: why nobody saw it for 2 hours 20 minutes

| What we could see | Why it showed nothing |
|---|---|
| API errors | The failed requests never arrived. The API had *fewer* requests, not more errors |
| Server health | All servers were healthy |
| Sign-ups | They continued, so the business looked normal |
| Browser errors | Nobody collected them |

We watched the servers, but not the thing that users want: a finished video. The missing signal was "users are active, but no video request arrives".

## What went well, and where we were lucky

- The developer found the exact cause, not only a symptom.
- The old version was still available, and it worked with the current data.
- **Luck:** a customer wrote to us. Without this message, the failure could have continued through the weekend.

## Corrective actions

"Shown" means that this repository contains a working version. The fictional company must still install it in its own system.

| # | Action | Type | Owner | Priority | Due | Status |
|---|---|---|---|---|---|---|
| 1 | Refund the 312 failed generations and tell the users | Repair | Backend + Support | **P0** | Same day | Open. [Script](../scripts/refund_incident.sql) tested |
| 2 | Reserve the credit and create the job in one database transaction. Charge only after success | Prevent | Backend | **P0** | 3 days | Shown |
| 3 | Deploy only with a script that tests the live page and restores the old version after a failure | Prevent | DevOps | **P0** | 3 days | [Shown](../evidence/task2-deploy-rollback.txt) |
| 4 | Use the relative address `/api` in the frontend, the same in each environment | Prevent | Frontend | **P1** | 1 week | Shown |
| 5 | A probe opens the live page every 30 seconds and tests its API address | Detect | DevOps | **P1** | 1 week | [Shown](../evidence/task3-incident-detection.txt) |
| 6 | Alert when users are active, but no video request arrives | Detect | DevOps | **P1** | 1 week | [Shown](../evidence/task3-incident-detection.txt) |
| 7 | One command for a rollback, and a practice each quarter | Shorten | DevOps | **P1** | 1 week | Command shown, practice open |
| 8 | Send alerts to a phone with an on-call plan. Show customer messages to the same team | Shorten | Product + DevOps | **P1** | 2 weeks | Open |
| 9 | Test the new version before users get it (blue-green deployment) | Prevent | DevOps | **P2** | 1 month | Open |
| 10 | Collect JavaScript errors from browsers | Detect | Frontend | **P2** | 1 month | Open |

## Plan to find the users and refund the credits

**Main rule: start from the credit records, not from the API logs.** The API has no record of these requests. A search in its logs would find zero affected users.

1. **Save the evidence** first: a database backup, the edge logs, and the frontend version.
2. **Find the failed deductions:** each deduction from 10:05 to 14:10 without a successful or running generation.
3. **Compare the number with 312.** If it is different, stop and find the reason. The script does this check itself.
4. **Dry run.** A second person reads the list of users and credits.
5. **Refund.** Each refund points to its deduction, and the database permits only one refund for each deduction. Thus a second run, or a refund that support already made, cannot pay twice.
6. **Look after 14:10, too.** A browser tab that was open before 14:10 can still have the bad frontend. Repeat steps 2–5 for the rest of the day.
7. **Confirm** that each balance is equal to the sum of its credit records.
8. **Tell each affected user**, also those who did not complain. Do not ask them to prove the loss.

The script was tested in a temporary database with 312 failed deductions from 140 fictional users, and 2 refunds by hand. It made 310 refunds. A second run made 0. A success, a running job, and an earlier failure got no refund ([evidence](../evidence/task5-refund-test.txt)). If the real system has no link between a deduction and its generation, compare the numbers for each user, and check the differences by hand.

> **Message to users:** On Friday from 10:20 to 14:10, Generate Video did not work. This was our error. You lost [N] credits, and we have returned them to your account. You do not need to do anything. We are sorry.

## What would have changed the result

These times were measured in this repository on one laptop. They are not a promise for the real system.

| Control | Effect on this incident | Measured |
|---|---|---|
| Smoke test in the deployment | **Prevents it.** The bad version is live for less than one minute, then the old version returns | 51 s until the old version was confirmed |
| Credit and job in one transaction | **Prevents the lost credits.** If the request does not arrive, no credit moves | All 173 users in our repeated incidents kept their 10 credits |
| Probe of the live page | **Shortens it.** The alert arrives in place of a WhatsApp message | 96 s, not 2 h 20 min |
| Alert "active users, no video request" | **Shortens it.** It also works if the probe has a fault | 196 s |
| Alert with a runbook | **Shortens the search.** Step 1 of the runbook shows the probe log, which contains the wrong address | Not measured |
| Rollback command | **Shortens the repair** | 45 s, not 40 min |

The incident had an average of 1.4 failures each minute. With an alert after 2 minutes and a repair in 10 minutes, about 16 generations would have failed, not 312 (calculated).

**A test of the API alone would not have helped.** The API was healthy the full time. The test must start at the page that the user sees.

## Open questions

1. Which component deducted the credits? Action 2 depends on this answer.
2. Why did the failures start 15 minutes after the deployment? Old pages in a browser or CDN cache are possible.
3. How many users are affected, and did some of them leave?

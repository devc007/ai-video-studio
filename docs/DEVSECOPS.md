# DevSecOps: checks in the pipeline

[.github/workflows/ci.yml](../.github/workflows/ci.yml) runs on each push to `main`, on each pull request, and every Monday. The Monday run is necessary because new vulnerabilities also appear in code that did not change.

[scripts/scan.sh](../scripts/scan.sh) does the scans. The same command works on a laptop, so a developer can find a problem before the push:

```bash
./scripts/scan.sh secrets
./scripts/scan.sh dependencies
./scripts/scan.sh config
APP_VERSION=v11 ./scripts/scan.sh images
./scripts/scan.sh third-party
```

## What blocks and what warns

| Check | Tool | Blocks the merge | Only warns | Reason |
|---|---|---|---|---|
| Secrets in all commits | Gitleaks | Every finding | – | A public secret is an incident, and a fix later does not help |
| Python packages | pip-audit | Every known vulnerability | – | There are few packages, and an update is cheap |
| Our container images | Trivy | High and critical, if a corrected version exists | High and critical without a corrected version | A block that nobody can correct only teaches people to ignore the gate |
| Dockerfiles | Trivy | High and critical mistakes | Low and medium mistakes | For example, a container that runs as root blocks |
| Third-party images (Postgres, Redis, Grafana, Prometheus, Alertmanager) | Trivy | – | High and critical, if a corrected version exists | We do not build them. A new finding must not stop an urgent fix of our code |
| Tests and alert rules | pytest, promtool | Every failure | – | They protect credits, access, and monitoring |
| Live stack | Smoke test, `security_test.py` | Every failure | – | A real start finds errors that a file check cannot find, such as a wrong API address |

**Who answers a warning?** The DevOps owner reads the warnings each Monday. Critical: correct in 7 days. High: 30 days. These times are targets for the fictional team.

## Exceptions

An accepted finding goes into [.trivyignore.yaml](../.trivyignore.yaml) with a reason and an end date. After this date, the scan blocks again. Thus nobody can forget an exception. The change needs a review, as each other change.

## How the pipeline protects itself

- It can only read the code (`contents: read`), and it needs no stored secrets.
- Each action has a commit ID, and each scanner has a digest. A person who changes a tag cannot change our pipeline.
- `init-env.sh` makes new random secrets for each run, and they are deleted with the runner.
- The scanners do not get the Docker socket. With it, a bad scanner could control the full computer.
- It uses `pull_request` and not `pull_request_target`, so code from a stranger gets no special permission.
- [Dependabot](../.github/dependabot.yml) proposes updates each week. They must pass the same checks.

## Necessary setting in GitHub

A workflow alone does not stop a direct push. In **Settings → Rules**, protect `main`: a pull request is necessary, and all jobs with "(blocks)" in the name must pass.

## Security alerts

Five alerts look for attacks on the running system: `PasswordGuessing`, `RepeatedAccessDenied`, `BulkExtraction`, `AbnormalRequestVolume`, and `AdminActivity`. All five fired in [planned tests](../evidence/task6-security-alerts.txt). The steps are in [ALERTS.md](ALERTS.md), and the general process is in [INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md).

#!/usr/bin/env bash
# Saves logs, alerts, and security records before you repair anything.
# A deployment or rollback deletes the container logs, so run this first.
# Use: ./scripts/collect_evidence.sh [reason]
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
folder="incidents/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$folder"
query() { docker compose exec -T postgres psql -U studio_owner -d studio --csv -c "$1"; }

{ echo "Reason: ${1:-not given}"; echo "Collected: $(date --iso-8601=seconds) by $(whoami)"
  echo "Version: $(cat .deploy/current 2>/dev/null || echo unknown), previous: $(cat .deploy/previous 2>/dev/null || echo unknown)"
  echo "Commit: $(git rev-parse HEAD 2>/dev/null || echo unknown)"; } > "$folder/summary.txt"
docker compose ps -a > "$folder/containers.txt"
docker compose images > "$folder/images.txt"
for service in $(docker compose config --services); do
  docker compose logs --no-color --timestamps "$service" > "$folder/log-$service.txt" 2>&1 || true
done
curl -fsS -m 10 http://127.0.0.1:9090/api/v1/alerts > "$folder/alerts.json" || echo "Prometheus did not answer" >&2
query "SELECT * FROM audit_log ORDER BY id" > "$folder/audit_log.csv"
query "SELECT id, user_id, status, cost, request_id, created_at, finished_at FROM jobs WHERE created_at > now() - interval '7 days' ORDER BY created_at" > "$folder/jobs.csv"
query "SELECT * FROM credit_ledger WHERE created_at > now() - interval '7 days' ORDER BY created_at" > "$folder/credit_ledger.csv"
# The checksums show later that nobody changed the files.
(cd "$folder" && sha256sum ./*.* > SHA256SUMS && chmod 400 ./*)
echo "Evidence is in $folder. It contains user data: do not send it to a public place."

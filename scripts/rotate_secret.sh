#!/usr/bin/env bash
# Replaces a leaked secret with a new random value and restarts the services that use it.
# Use: ./scripts/rotate_secret.sh JWT_SECRET
# A new JWT_SECRET logs out all users. Running jobs continue after the restart.
set -euo pipefail
source "$(dirname "$0")/lib.sh"

name="${1:-}"
case "$name" in
  JWT_SECRET|API_DB_PASSWORD|WORKER_DB_PASSWORD|REDIS_PASSWORD|POSTGRES_PASSWORD) ;;
  *) sed -n 2,4p "$0"; echo "Permitted: JWT_SECRET API_DB_PASSWORD WORKER_DB_PASSWORD REDIS_PASSWORD POSTGRES_PASSWORD" >&2; exit 1 ;;
esac
new="$(openssl rand -hex 32)"
if [ "$name" = POSTGRES_PASSWORD ]; then
  # Postgres reads this variable only when its volume is empty, so change the login directly.
  docker compose exec -T postgres psql -q -U studio_owner -d studio -v ON_ERROR_STOP=1 \
    <<<"ALTER ROLE studio_owner PASSWORD '$new';"
fi
sed -i "s/^$name=.*/$name=$new/" .env
step "New $name is in .env. Restart the services that use it"
activate "$(setting APP_VERSION)" && step "ROTATED $name"

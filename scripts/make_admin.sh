#!/usr/bin/env bash
# Gives the admin role to an existing account. Use: ./scripts/make_admin.sh asha@example.test
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# = 1 ] || { sed -n 2p "$0"; exit 1; }
docker compose exec -T postgres psql -U studio_owner -d studio -v ON_ERROR_STOP=1 -v email="$1" \
  <<<"UPDATE users SET role = 'admin' WHERE email = :'email';"

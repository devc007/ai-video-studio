# Shared functions for deploy.sh and rollback.sh
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -f .env ] || { echo "Run ./scripts/init-env.sh first." >&2; exit 1; }
mkdir -p .deploy
exec 9> .deploy/lock
flock -n 9 || { echo "Another deployment is in progress." >&2; exit 1; }

step() { echo "[$(date +%H:%M:%S)] $*"; }
setting() { sed -n "s/^$1=//p" .env | tail -1; }

# Wait until each main service is healthy.
all_healthy() {
  local services=(proxy api worker reconciler postgres redis) states healthy
  local expected=${#services[@]}
  for _ in $(seq 1 45); do
    states="$(docker compose ps --format '{{.Service}} {{.Health}}' "${services[@]}" | sort -u)"
    healthy="$(grep -c ' healthy$' <<<"$states" || true)"
    if [ "$healthy" -eq "$expected" ] && [ "$(wc -l <<<"$states")" -eq "$expected" ]; then
      echo "  PASS  All $expected main services are healthy"; return 0
    fi
    sleep 2
  done
  echo "  FAIL  Only $healthy of $expected services are healthy"
  docker compose ps --format '        {{.Service}}: {{.Status}}'
  return 1
}

# Start one version of the app and the frontend, then test it. The data stays.
activate() {
  sed -i "s/^APP_VERSION=.*/APP_VERSION=$1/" .env
  APP_VERSION="$1" docker compose up -d --no-build --quiet-pull 2>&1 | grep -E 'Error|unhealthy|failed' || true
  # Read changed alert rules. These containers do not restart when only a file changes.
  docker compose kill -s SIGHUP prometheus alertmanager >/dev/null 2>&1 || true
  python3 scripts/smoke_test.py --version "$1" --url "http://127.0.0.1:$(setting HTTP_PORT)" &&
    all_healthy
}

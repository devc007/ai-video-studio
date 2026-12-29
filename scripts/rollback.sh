#!/usr/bin/env bash
# Starts an old version again. It does not build, and it does not change the database.
# Use: ./scripts/rollback.sh [version]
set -euo pipefail
source "$(dirname "$0")/lib.sh"

now="$(cat .deploy/current 2>/dev/null || true)"
target="${1:-$(cat .deploy/previous 2>/dev/null || true)}"
[ -n "$target" ] || { echo "No previous version is recorded." >&2; exit 1; }
for image in app proxy; do
  docker image inspect "ai-video-studio-$image:$target" >/dev/null 2>&1 ||
    { echo "Image ai-video-studio-$image:$target does not exist." >&2; exit 1; }
done

step "Roll back: ${now:-unknown} -> $target"
if activate "$target"; then
  [ -z "$now" ] || echo "$now" > .deploy/previous
  echo "$target" > .deploy/current
  step "ROLLED BACK to $target"
else
  step "ROLLBACK FAILED. Follow the incident runbook."; exit 1
fi

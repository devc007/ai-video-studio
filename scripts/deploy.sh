#!/usr/bin/env bash
# Builds a new version, starts it, and tests it. If the test fails, the old version returns.
# Use: ./scripts/deploy.sh [version]
set -euo pipefail
source "$(dirname "$0")/lib.sh"

version="${1:-}"
if [ -z "$version" ]; then
  version="$(git rev-parse --short HEAD 2>/dev/null || echo nogit)"
  # Files that are not committed get a time stamp, so a tag always means one exact build.
  [ -z "$(git status --porcelain 2>/dev/null)" ] || version="$version-$(date +%Y%m%d%H%M%S)"
fi
[[ "$version" =~ ^[A-Za-z0-9._-]{1,60}$ ]] || { echo "Bad version name: $version" >&2; exit 1; }
if docker image inspect "ai-video-studio-app:$version" >/dev/null 2>&1; then
  echo "Version $version exists already. Use rollback.sh, or choose a new version." >&2; exit 1
fi
old="$(cat .deploy/current 2>/dev/null || true)"

step "Build $version"
APP_VERSION="$version" docker compose build -q
step "Start $version (old version: ${old:-none})"
if activate "$version"; then
  [ -z "$old" ] || echo "$old" > .deploy/previous
  echo "$version" > .deploy/current
  step "DEPLOYED $version"
  exit 0
fi
step "SMOKE TEST FAILED for $version"
if [ -n "$old" ]; then
  step "Restore $old"
  if activate "$old"; then
    step "RESTORED $old"
  else
    step "RESTORE FAILED. Follow the incident runbook."
  fi
fi
exit 1

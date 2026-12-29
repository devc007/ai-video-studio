#!/usr/bin/env bash
# Runs the automatic tests in an isolated stack, then removes that stack.
set -euo pipefail
cd "$(dirname "$0")/.."
trap 'docker compose -f compose.test.yml down -v --remove-orphans >/dev/null 2>&1' EXIT
docker compose -f compose.test.yml build -q tests
docker compose -f compose.test.yml run --rm tests

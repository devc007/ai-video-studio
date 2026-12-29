#!/usr/bin/env bash
# Checks the Prometheus and Alertmanager files and runs the alert unit tests.
set -euo pipefail
cd "$(dirname "$0")/../monitoring"
docker run --rm --network none -v "$PWD/prometheus:/p:ro" -w /p --entrypoint sh prom/prometheus:v3.5.0 \
  -c 'promtool check config --syntax-only prometheus.yml && promtool check rules alerts.yml && promtool test rules alerts.test.yml'
docker run --rm --network none -v "$PWD/alertmanager:/a:ro" --entrypoint amtool prom/alertmanager:v0.28.1 \
  check-config /a/alertmanager.yml

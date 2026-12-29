#!/usr/bin/env bash
# Makes .env from .env.example and replaces each "change-me" with a random value.
set -euo pipefail
cd "$(dirname "$0")/.."
[ ! -e .env ] || { echo ".env exists already. No change."; exit 0; }
umask 077
while IFS= read -r line; do
  case "$line" in
    *=change-me) echo "${line%change-me}$(openssl rand -hex 32)" ;;
    *) echo "$line" ;;
  esac
done < .env.example > .env
echo "Made .env with random secrets."

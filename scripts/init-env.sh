#!/usr/bin/env bash
# Makes .env from .env.example. Each "change-me" becomes a random value.
# If .env exists, it adds only the missing settings and changes nothing else.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
new=0
[ -e .env ] || { new=1; : > .env; }
while IFS= read -r line; do
  name="${line%%=*}"
  case "$line" in
    [A-Z]*=*) ! grep -q "^$name=" .env || continue ;;
    *) [ "$new" = 1 ] || continue ;;
  esac
  case "$line" in
    *=change-me) line="$name=$(openssl rand -hex 32)" ;;
  esac
  echo "$line" >> .env
  [ "$new" = 1 ] || echo "Added $name"
done < .env.example
echo ".env is ready."

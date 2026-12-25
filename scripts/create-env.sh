#!/usr/bin/env bash
# Write a random PostgreSQL password to .env, unless one is already set there or in
# the environment. Compose and the API read it from .env.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -n "${POSTGRES_PASSWORD:-}" ]] || grep -qsE '^POSTGRES_PASSWORD=.' .env; then
  exit 0
fi
password="$(openssl rand -hex 24)"
umask 077
if [[ -s .env && -n "$(tail -c 1 .env)" ]]; then echo >> .env; fi  # no newline at the end
echo "POSTGRES_PASSWORD=${password}" >> .env
echo "Wrote a new POSTGRES_PASSWORD to .env"

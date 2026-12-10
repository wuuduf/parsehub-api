#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
docker compose -f compose.prod.yaml pull
docker compose -f compose.prod.yaml up -d --wait --wait-timeout 120 --remove-orphans
docker compose -f compose.prod.yaml ps

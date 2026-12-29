#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
project="celery-checks-$$-$RANDOM-$RANDOM"
compose=(docker compose --env-file /dev/null -p "$project" -f compose.yaml)

if ! docker image inspect baserow-celery-checks:local >/dev/null 2>&1; then
    "${compose[@]}" build checks
fi

trap '"${compose[@]}" down -v --timeout 5' EXIT
"${compose[@]}" run --rm checks "$@"

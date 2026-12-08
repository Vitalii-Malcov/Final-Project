#!/usr/bin/env bash
# Full Postman collection through Newman against an ISOLATED stack (throwaway MySQL, port 8010, clean cache).
# Usage: bash postman/run-newman.sh            (uses production default rate limits)
# Env:   NEWMAN_WORKERS=3  gunicorn workers of the test stack (default 1)
#        NEWMAN_KEEP=1     keep the stack running afterwards (default: remove it with its data)
# Never point this collection at a real server: it creates users, listings and bookings.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
export NEWMAN_DEMO_PASSWORD="$(python -c 'import secrets; print(secrets.token_urlsafe(18) + "-Aa1")')"
COMPOSE="docker compose -f postman/docker-compose.newman.yml"
cleanup() { [ "${NEWMAN_KEEP:-0}" = "1" ] || $COMPOSE down -v --remove-orphans >/dev/null 2>&1; }
trap cleanup EXIT
$COMPOSE down -v --remove-orphans >/dev/null 2>&1 || true
$COMPOSE up -d --build >/dev/null
echo "waiting for the API..."
for _ in $(seq 1 90); do
  if curl -fs "http://127.0.0.1:8010/api/v1/listings/?page_size=1" >/dev/null 2>&1; then break; fi
  sleep 2
done
curl -fs "http://127.0.0.1:8010/api/v1/listings/?page_size=1" >/dev/null || { $COMPOSE logs web | tail -30; exit 1; }
mkdir -p postman/reports
docker run --rm --network rental-newman_default \
  -v "$PWD/postman:/etc/newman" postman/newman:6-alpine \
  run rental-housing.postman_collection.json \
  --env-var "base_url=http://web:8000/api/v1" \
  --env-var "demo_tenant_email=tenant01@demo.rental-housing.test" \
  --env-var "demo_tenant_password=$NEWMAN_DEMO_PASSWORD" \
  --env-var "demo_landlord_email=landlord01@demo.rental-housing.test" \
  --env-var "demo_landlord_password=$NEWMAN_DEMO_PASSWORD" \
  --reporters cli,json --reporter-json-export /etc/newman/reports/last-run.json \
  --color off "$@"

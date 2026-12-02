#!/usr/bin/env bash
# Update der laufenden Anwendung auf dem Server: neuen Code holen, neu bauen, neu starten.
# Migrationen laufen automatisch beim Start des Containers "web".
# Aufruf:  bash deploy/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/.."

git pull --ff-only
docker compose --env-file .env.production -f docker-compose.ec2.yml up -d --build
docker image prune -f >/dev/null
docker compose --env-file .env.production -f docker-compose.ec2.yml ps

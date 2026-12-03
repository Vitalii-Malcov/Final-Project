#!/usr/bin/env bash
# Rollback der Anwendung auf die vorherige funktionierende Version, ohne neu zu bauen.
#
# Vor jedem Update einmal die aktuelle Version sichern (Image-Tag "rollback" + Kopie des Codes):
#   bash deploy/rollback.sh --prepare
# Bei Problemen nach dem Update zurückrollen:
#   bash deploy/rollback.sh
#
# Die Datenbank wird nicht angefasst. Das ist nur sicher, solange das Update keine neuen
# Migrationen enthält (bei diesem Update: keine). Sonst zuerst die Migrationen prüfen.
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE="docker compose --env-file .env.production -f docker-compose.ec2.yml"
BACKUP_DIR="$(pwd).rollback"
# Name des web-Images aus der Compose-Konfiguration (z. B. final-project-web).
IMAGE="$($COMPOSE config --images | grep -E -- '-web$' | head -n 1)"
if [ -z "$IMAGE" ]; then
  echo "Image des Dienstes web nicht gefunden." >&2
  exit 1
fi

if [ "${1:-}" = "--prepare" ]; then
  docker tag "$IMAGE:latest" "$IMAGE:rollback"
  rm -rf "$BACKUP_DIR"
  cp -a "$(pwd)" "$BACKUP_DIR"   # inkl. .env.production (Rechte bleiben erhalten)
  echo "Sicherung angelegt: Image $IMAGE:rollback und Code in $BACKUP_DIR"
  exit 0
fi

if ! docker image inspect "$IMAGE:rollback" >/dev/null 2>&1; then
  echo "Kein Image $IMAGE:rollback vorhanden. Zuerst 'bash deploy/rollback.sh --prepare' vor dem Update ausführen." >&2
  exit 1
fi

echo "==> Image zurücksetzen"
docker tag "$IMAGE:rollback" "$IMAGE:latest"

if [ -d "$BACKUP_DIR" ]; then
  echo "==> Code aus der Sicherung wiederherstellen"
  cp -a "$BACKUP_DIR"/. .
fi

echo "==> Anwendung mit dem alten Image neu starten (ohne Build)"
$COMPOSE up -d --no-build --force-recreate web
$COMPOSE ps

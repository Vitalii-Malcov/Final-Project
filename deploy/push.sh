#!/usr/bin/env bash
# Liefert die aktuelle Version (Git-Commit HEAD) auf den EC2-Server und startet dort das Update.
# Läuft auf dem PC (Git Bash/Linux/macOS). Auf dem Server gibt es kein Git-Repository: der Code
# wird mit "git archive" gepackt und per SSH entpackt (es werden nur COMMITTETE Dateien gesendet:
# keine .env-Dateien, keine unversionierten Notizen, kein docs/defense).
#
# Aufruf:
#   DEPLOY_HOST=ubuntu@<elastic-ip> bash deploy/push.sh [--allow-migrations] [--force]
# Optional: DEPLOY_KEY (Standard ~/.ssh/rental-housing-key.pem), REMOTE_DIR (Standard ~/Final-Project).
set -euo pipefail
cd "$(dirname "$0")/.."

HOST="${DEPLOY_HOST:?DEPLOY_HOST setzen, z. B. DEPLOY_HOST=ubuntu@<elastic-ip>}"
KEY="${DEPLOY_KEY:-$HOME/.ssh/rental-housing-key.pem}"
REMOTE_DIR="${REMOTE_DIR:-Final-Project}"
INCOMING="$REMOTE_DIR.incoming"
[ -f "$KEY" ] || { echo "SSH-Schlüssel nicht gefunden: $KEY" >&2; exit 1; }

# Версия = commit SHA. Незакоммиченные изменения в архив не попадают, поэтому не даём их «потерять».
if ! git diff --quiet HEAD --; then
  echo "Es gibt nicht committete Änderungen an versionierten Dateien. Erst committen: die Version ist der Commit." >&2
  exit 1
fi
VERSION="$(git rev-parse --short=12 HEAD)"
echo "==> Version $VERSION wird zu $HOST hochgeladen"

ssh_run() { ssh -i "$KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new "$HOST" "$@"; }

ssh_run "rm -rf ~/'$INCOMING' && mkdir -p ~/'$INCOMING'"
# core.autocrlf=false: unter Windows liefert "git archive" sonst CRLF-Dateien (ein \r am Ende von
# "image: nginx:..." machte den Image-Namen ungültig). Der Server braucht exakt die Bytes des Commits.
git -c core.autocrlf=false archive --format=tar HEAD | ssh_run "tar -xf - -C ~/'$INCOMING'"
# Gegenprobe auf dem Server: keine CR-Zeichen in den Dateien, die deploy.sh/Docker parsen.
CR_COUNT="$(ssh_run "cd ~/'$INCOMING' && cat docker-compose.ec2.yml Dockerfile deploy/*.sh | tr -cd '\r' | wc -c" | tr -d '[:space:]')"
if [ "${CR_COUNT:-x}" != "0" ]; then
  echo "CRLF im hochgeladenen Archiv gefunden (CR=$CR_COUNT): Abbruch, nichts umgeschaltet." >&2
  exit 1
fi
ssh_run "echo '$VERSION' > ~/'$INCOMING'/VERSION"

# Auf dem Server das Skript der NEUEN Version ausführen; Optionen werden durchgereicht.
ssh_run "bash ~/'$INCOMING'/deploy/deploy.sh $*"

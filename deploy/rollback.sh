#!/usr/bin/env bash
# Rollback der Anwendung auf die Version vor dem letzten Update (auf dem Server).
#   bash deploy/rollback.sh
#
# Die Rücksicherung legt deploy.sh automatisch vor jedem Update an (nichts mehr manuell vorbereiten):
#   - Code ohne .env*, certs, .git, Schlüssel, lokale Datenbanken: ~/Final-Project.rollback
#   - das vorher laufende Docker-Image: Tag :rollback
# Wiederhergestellt wird der Code EXAKT (von der neuen Version hinzugefügte Dateien werden entfernt).
# .env.production, certs/ und die Let's-Encrypt-Zertifikate (Docker-Volume) bleiben unverändert.
#
# WICHTIG: Ein Image-Rollback setzt die Datenbank NICHT zurück. Hat das letzte Update Migrationen
# angewendet, bricht das Skript mit einer Erklärung ab. RDS wird hier nie automatisch wiederhergestellt.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ROLLBACK_DIR="$APP_DIR.rollback"
# shellcheck source=lib.sh
source "$APP_DIR/deploy/lib.sh"

main() {
  command -v docker >/dev/null || die "docker nicht gefunden."
  [ -f "$APP_DIR/$ENV_FILE" ] || die "$APP_DIR/$ENV_FILE fehlt."
  do_rollback
}

# Alles in einer Funktion + exit: Bash liest das Skript bis zum Ende, bevor der Code ersetzt wird.
main "$@"
exit 0

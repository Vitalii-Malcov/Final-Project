#!/usr/bin/env bash
# Rolls the application back to the version before the last update (on the server).
#   bash deploy/rollback.sh
#
# deploy.sh creates the backup automatically before every update (nothing to prepare by hand):
#   - code without .env*, certs, .git, keys, local databases: ~/Final-Project.rollback
#   - the Docker image that was running before: tag :rollback
# The code is restored EXACTLY (files added by the new version are removed).
# .env.production, certs/ and the Let's Encrypt certificates (Docker volume) stay unchanged.
#
# IMPORTANT: an image rollback does NOT roll the database back. If the last update applied
# migrations, the script aborts with an explanation. RDS is never restored automatically here.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ROLLBACK_DIR="$APP_DIR.rollback"
# shellcheck source=lib.sh
source "$APP_DIR/deploy/lib.sh"

main() {
  command -v docker >/dev/null || die "docker not found."
  [ -f "$APP_DIR/$ENV_FILE" ] || die "$APP_DIR/$ENV_FILE is missing."
  do_rollback
}

# Everything in one function + exit: Bash reads the script to the end before the code is replaced.
main "$@"
exit 0

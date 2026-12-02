#!/usr/bin/env bash
# Erzeugt .env.production auf dem Server. Geheimnisse werden NICHT angezeigt und
# nicht in die Shell-History geschrieben: SECRET_KEY wird zufällig erzeugt, das
# Datenbankpasswort wird verdeckt abgefragt.
# Aufruf:  bash deploy/make-env.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -f .env.production ]; then
  echo ".env.production existiert bereits. Zum Neuanlegen zuerst löschen." >&2
  exit 1
fi

read -r -p "Domain (z. B. 3-120-1-2.sslip.io): " DOMAIN
read -r -p "E-Mail für Let's Encrypt: " LE_EMAIL
read -r -p "RDS-Endpoint (Hostname): " DB_HOST
read -r -p "Datenbankname [rental_housing]: " DB_NAME
read -r -p "Datenbankbenutzer [rental_user]: " DB_USER
read -r -s -p "Datenbankpasswort (Eingabe unsichtbar): " DB_PASS
echo

DB_NAME="${DB_NAME:-rental_housing}"
DB_USER="${DB_USER:-rental_user}"
# 64 zufällige Zeichen ohne '$' und Anführungszeichen (stören Docker Compose).
SECRET_KEY="$(head -c 96 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 64)"

umask 077
cat > .env.production <<EOF
SECRET_KEY='${SECRET_KEY}'
DEBUG=False
DOMAIN=${DOMAIN}
LETSENCRYPT_EMAIL=${LE_EMAIL}
ALLOWED_HOSTS=${DOMAIN}
CSRF_TRUSTED_ORIGINS=https://${DOMAIN}
MYSQL=True
MYSQL_DATABASE=${DB_NAME}
MYSQL_USER=${DB_USER}
MYSQL_PASSWORD='${DB_PASS}'
MYSQL_HOST=${DB_HOST}
MYSQL_PORT=3306
BOOKING_CANCELLATION_DEADLINE_DAYS=1
GUNICORN_WORKERS=2
EOF
chmod 600 .env.production
echo ".env.production angelegt (Rechte 600)."

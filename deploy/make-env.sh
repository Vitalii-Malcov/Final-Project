#!/usr/bin/env bash
# Creates .env.production on the server. Secrets are NOT displayed and
# not written to the shell history: SECRET_KEY is generated randomly, the
# database password is asked for with hidden input.
# Usage:  bash deploy/make-env.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -f .env.production ]; then
  echo ".env.production already exists. Delete it first to create it again." >&2
  exit 1
fi

read -r -p "Domain (e.g. 3-120-1-2.sslip.io): " DOMAIN
read -r -p "E-mail for Let's Encrypt: " LE_EMAIL
read -r -p "RDS endpoint (hostname): " DB_HOST
read -r -p "Database name [rental_housing]: " DB_NAME
read -r -p "Database user [rental_user]: " DB_USER
read -r -s -p "Database password (input is hidden): " DB_PASS
echo

DB_NAME="${DB_NAME:-rental_housing}"
DB_USER="${DB_USER:-rental_user}"
# 64 random characters without '$' and quotation marks (they interfere with Docker Compose).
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
echo ".env.production created (mode 600)."

#!/usr/bin/env bash
# Erste Ausstellung des Let's-Encrypt-Zertifikats und Start der gesamten Anwendung.
# Voraussetzungen: .env.production existiert, DOMAIN zeigt auf die Elastic IP dieses Servers,
# Security Group der EC2-Instanz erlaubt Port 80 und 443 aus dem Internet.
# Test ohne Limits von Let's Encrypt:  STAGING=1 bash deploy/init-https.sh
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE="docker compose --env-file .env.production -f docker-compose.ec2.yml"
# Nur die zwei benötigten Werte lesen (die Datei wird nicht als Shell-Skript ausgeführt).
DOMAIN="$(grep -E '^DOMAIN=' .env.production | cut -d= -f2-)"
EMAIL="$(grep -E '^LETSENCRYPT_EMAIL=' .env.production | cut -d= -f2-)"
if [ -z "$DOMAIN" ]; then
  echo "DOMAIN muss in .env.production stehen." >&2
  exit 1
fi
# Ohne E-Mail: Registrierung ohne Kontaktadresse (keine Ablauf-Erinnerungen von Let's Encrypt).
if [ -n "$EMAIL" ]; then EMAIL_ARG="--email $EMAIL"; else EMAIL_ARG="--register-unsafely-without-email"; fi

STAGING_ARG=""
[ "${STAGING:-0}" = "1" ] && STAGING_ARG="--staging"

echo "==> Schritt 1: temporärer Webserver nur für die Zertifikatsprüfung (Port 80)"
$COMPOSE --profile bootstrap up -d nginx-bootstrap

echo "==> Schritt 2: Zertifikat für $DOMAIN anfordern"
if ! $COMPOSE run --rm --entrypoint certbot certbot certonly --webroot -w /var/www/certbot \
     -d "$DOMAIN" $EMAIL_ARG --agree-tos --no-eff-email --non-interactive $STAGING_ARG; then
  $COMPOSE --profile bootstrap stop nginx-bootstrap
  echo "Zertifikat fehlgeschlagen. Prüfen: DNS zeigt auf diesen Server? Port 80 in der Security Group offen?" >&2
  exit 1
fi

echo "==> Schritt 3: temporären Webserver beenden und die Anwendung starten"
$COMPOSE --profile bootstrap stop nginx-bootstrap
$COMPOSE --profile bootstrap rm -f nginx-bootstrap
$COMPOSE up -d --build

echo "Fertig: https://$DOMAIN/"

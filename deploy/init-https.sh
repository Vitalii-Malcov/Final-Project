#!/usr/bin/env bash
# First issuance of the Let's Encrypt certificate and start of the whole application.
# Prerequisites: .env.production exists, DOMAIN points to the Elastic IP of this server,
# the security group of the EC2 instance allows ports 80 and 443 from the internet.
# Test without Let's Encrypt limits:  STAGING=1 bash deploy/init-https.sh
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE="docker compose --env-file .env.production -f docker-compose.ec2.yml"
# Read only the two required values (the file is not executed as a shell script).
# "|| true": grep without a match returns exit code 1; under "set -e -o pipefail" the script would otherwise
# end silently instead of printing the readable error message below.
DOMAIN="$({ grep -E '^DOMAIN=' .env.production || true; } | head -n 1 | cut -d= -f2- | tr -d "'\"")"
EMAIL="$({ grep -E '^LETSENCRYPT_EMAIL=' .env.production || true; } | head -n 1 | cut -d= -f2- | tr -d "'\"")"
if [ -z "$DOMAIN" ]; then
  echo "DOMAIN is missing in .env.production (e.g. DOMAIN=3-77-211-172.sslip.io)." >&2
  exit 1
fi
# Valid hostname: letters, digits, dots, hyphens; at least one dot.
if ! [[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z0-9-]+$ ]]; then
  echo "DOMAIN in .env.production is not a valid hostname: '$DOMAIN'." >&2
  exit 1
fi
# Without an e-mail (LETSENCRYPT_EMAIL empty or absent): registration without a contact address
# (no expiry reminders from Let's Encrypt). This is how the certificate is registered on the server.
if [ -n "$EMAIL" ]; then EMAIL_ARG="--email $EMAIL"; else EMAIL_ARG="--register-unsafely-without-email"; fi

STAGING_ARG=""
[ "${STAGING:-0}" = "1" ] && STAGING_ARG="--staging"

echo "==> Step 1: temporary web server only for the certificate validation (port 80)"
$COMPOSE --profile bootstrap up -d nginx-bootstrap

echo "==> Step 2: request the certificate for $DOMAIN"
if ! $COMPOSE run --rm --entrypoint certbot certbot certonly --webroot -w /var/www/certbot \
     -d "$DOMAIN" $EMAIL_ARG --agree-tos --no-eff-email --non-interactive $STAGING_ARG; then
  $COMPOSE --profile bootstrap stop nginx-bootstrap
  echo "Certificate request failed. Check: does DNS point to this server? Is port 80 open in the security group?" >&2
  exit 1
fi

echo "==> Step 3: stop the temporary web server and start the application"
$COMPOSE --profile bootstrap stop nginx-bootstrap
$COMPOSE --profile bootstrap rm -f nginx-bootstrap
$COMPOSE up -d --build

echo "Done: https://$DOMAIN/"

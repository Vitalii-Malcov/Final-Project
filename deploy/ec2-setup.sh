#!/usr/bin/env bash
# Einmalige Einrichtung einer frischen EC2-Instanz (Ubuntu 24.04 LTS).
# Aufruf auf dem Server:  bash deploy/ec2-setup.sh
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Bitte als normaler Benutzer (ubuntu) ausführen, nicht als root." >&2
  exit 1
fi

echo "==> Pakete aktualisieren"
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl git cron

echo "==> Docker und Docker Compose installieren (offizielles Skript von Docker)"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"

# Kleine Instanzen (1-2 GB RAM) brauchen beim Docker-Build Auslagerungsspeicher,
# sonst beendet der Kernel den Build wegen Speichermangel.
if ! swapon --show | grep -q /swapfile; then
  echo "==> 2 GB Swap anlegen"
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

# Nginx muss erneuerte Let's-Encrypt-Zertifikate neu laden. Der Certbot-Container erneuert
# die Dateien selbst; dieser Cron-Eintrag lädt täglich die Nginx-Konfiguration neu.
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CRON_LINE="0 4 * * * cd $PROJECT_DIR && docker compose --env-file .env.production -f docker-compose.ec2.yml exec -T nginx nginx -s reload >/dev/null 2>&1"
( crontab -l 2>/dev/null | grep -vF "nginx -s reload"; echo "$CRON_LINE" ) | crontab -

echo
echo "Fertig. Bitte einmal ab- und wieder anmelden (damit die Gruppe 'docker' gilt),"
echo "danach: bash deploy/make-env.sh"

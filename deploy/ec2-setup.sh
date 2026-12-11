#!/usr/bin/env bash
# One-time setup of a fresh EC2 instance (Ubuntu 24.04 LTS).
# Usage on the server:  bash deploy/ec2-setup.sh
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Please run as a normal user (ubuntu), not as root." >&2
  exit 1
fi

echo "==> Updating packages"
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl git cron

echo "==> Installing Docker and Docker Compose (official Docker script)"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"

# Small instances (1-2 GB RAM) need swap space during the Docker build,
# otherwise the kernel kills the build because of lack of memory.
if ! swapon --show | grep -q /swapfile; then
  echo "==> Creating 2 GB of swap"
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

# Nginx must reload renewed Let's Encrypt certificates. The Certbot container renews
# the files itself; this cron entry reloads the Nginx configuration daily.
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CRON_LINE="0 4 * * * cd $PROJECT_DIR && docker compose --env-file .env.production -f docker-compose.ec2.yml exec -T nginx nginx -s reload >/dev/null 2>&1"
( crontab -l 2>/dev/null | grep -vF "nginx -s reload"; echo "$CRON_LINE" ) | crontab -

echo
echo "Done. Please log out and log in once (so that the 'docker' group takes effect),"
echo "then: bash deploy/make-env.sh"

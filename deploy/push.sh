#!/usr/bin/env bash
# Delivers the current version (Git commit HEAD) to the EC2 server and starts the update there.
# Runs on the PC (Git Bash/Linux/macOS). There is no Git repository on the server: the code
# is packed with "git archive" and unpacked over SSH (only COMMITTED files are sent:
# no .env files, no unversioned notes, no docs/defense).
#
# Usage:
#   DEPLOY_HOST=ubuntu@<elastic-ip> bash deploy/push.sh [--allow-migrations] [--force]
# Optional: DEPLOY_KEY (default ~/.ssh/rental-housing-key.pem), REMOTE_DIR (default ~/Final-Project).
set -euo pipefail
cd "$(dirname "$0")/.."

HOST="${DEPLOY_HOST:?Set DEPLOY_HOST, e.g. DEPLOY_HOST=ubuntu@<elastic-ip>}"
KEY="${DEPLOY_KEY:-$HOME/.ssh/rental-housing-key.pem}"
REMOTE_DIR="${REMOTE_DIR:-Final-Project}"
INCOMING="$REMOTE_DIR.incoming"
[ -f "$KEY" ] || { echo "SSH key not found: $KEY" >&2; exit 1; }

# Version = commit SHA. Uncommitted changes do not get into the archive, so we do not let them be "lost".
if ! git diff --quiet HEAD --; then
  echo "There are uncommitted changes to tracked files. Commit first: the version is the commit." >&2
  exit 1
fi
VERSION="$(git rev-parse --short=12 HEAD)"
echo "==> Uploading version $VERSION to $HOST"

ssh_run() { ssh -i "$KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new "$HOST" "$@"; }

ssh_run "rm -rf ~/'$INCOMING' && mkdir -p ~/'$INCOMING'"
# core.autocrlf=false: on Windows "git archive" would otherwise produce CRLF files (a \r at the end of
# "image: nginx:..." made the image name invalid). The server needs exactly the bytes of the commit.
git -c core.autocrlf=false archive --format=tar HEAD | ssh_run "tar -xf - -C ~/'$INCOMING'"
# Cross-check on the server: no CR characters in the files that deploy.sh/Docker parse.
CR_COUNT="$(ssh_run "cd ~/'$INCOMING' && cat docker-compose.ec2.yml Dockerfile deploy/*.sh | tr -cd '\r' | wc -c" | tr -d '[:space:]')"
if [ "${CR_COUNT:-x}" != "0" ]; then
  echo "CRLF found in the uploaded archive (CR=$CR_COUNT): aborting, nothing was switched over." >&2
  exit 1
fi
ssh_run "echo '$VERSION' > ~/'$INCOMING'/VERSION"

# Run the script of the NEW version on the server; options are passed through.
ssh_run "bash ~/'$INCOMING'/deploy/deploy.sh $*"

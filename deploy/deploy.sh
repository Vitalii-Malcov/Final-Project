#!/usr/bin/env bash
# Update of the running application on the server (EC2). There is NO Git repository on the server:
# the new code arrives as an archive over SSH (deploy/push.sh on the PC uploads it to
# ~/Final-Project.incoming and starts this script from there).
#
# Usage (normally through push.sh):
#   bash ~/Final-Project.incoming/deploy/deploy.sh [--allow-migrations] [--force]
#
# Flow: record the current version -> build the new image -> checks (check --deploy, migrations,
# OpenAPI, nginx -t) -> backup (code without secrets + image tag :rollback) -> switch over
# -> wait for "healthy" -> check HTTP/HTTPS -> automatic rollback on failure.
#
# New migrations: an image rollback does NOT roll the database back. If there are new migrations,
# the script aborts (create an RDS snapshot first, then --allow-migrations). After that the
# automatic rollback is disabled for safety.
set -euo pipefail

INCOMING="$(cd "$(dirname "$0")/.." && pwd)"
APP_DIR="${APP_DIR:-$HOME/Final-Project}"
ROLLBACK_DIR="$APP_DIR.rollback"
# shellcheck source=lib.sh
source "$INCOMING/deploy/lib.sh"

ALLOW_MIGRATIONS=0
FORCE=0
for arg in "$@"; do
  case "$arg" in
    --allow-migrations) ALLOW_MIGRATIONS=1 ;;
    --force) FORCE=1 ;;
    *) die "Unknown option: $arg (allowed: --allow-migrations, --force)" ;;
  esac
done

main() {
  command -v docker >/dev/null || die "docker not found."
  assert_app_dir "$APP_DIR"
  [ -f "$APP_DIR/$ENV_FILE" ] || die "$APP_DIR/$ENV_FILE is missing (run deploy/make-env.sh first)."
  [ -f "$INCOMING/VERSION" ] || die "The VERSION file is missing in $INCOMING: upload through deploy/push.sh."
  [ "$INCOMING" != "$APP_DIR" ] || die "deploy.sh must run from the directory with the NEW version (~/Final-Project.incoming)."

  local plan cur_ref new_version cur_version cur_image new_image="$WEB_IMAGE:candidate" migrations="none" pending
  new_version="$(tr -d '[:space:]' < "$INCOMING/VERSION")"
  cur_version="$(tr -d '[:space:]' < "$APP_DIR/VERSION" 2>/dev/null || true)"
  cur_version="${cur_version:-unknown}"
  cur_image="$(running_web_image_id)"
  cur_ref="$(running_web_image_ref)"

  log "Current version: $cur_version | new version: $new_version"
  log "Running web image: ${cur_image:-none (web is not running)}"
  if [ "$cur_version" = "$new_version" ] && [ "$FORCE" != "1" ]; then
    log "This version is already running. Use --force to roll it out anyway."
    exit 0
  fi

  log "Step 1/7: build the new image ($WEB_IMAGE:$new_version), the running one stays untouched"
  docker build -t "$WEB_IMAGE:$new_version" -t "$new_image" "$(native "$INCOMING")"

  log "Step 2/7: checks with the NEW image, before switching over"
  docker_run_app "$new_image" python manage.py check --deploy --fail-level ERROR
  docker_run_app "$new_image" python manage.py makemigrations --check --dry-run
  docker_run_app "$new_image" python manage.py spectacular --validate --fail-on-warn --file /dev/null
  nginx_config_test "$INCOMING"
  # Capture the output first (checking the exit code), then search it: otherwise a showmigrations
  # error (for example, the DB is unreachable) would look like "no unapplied migrations".
  plan="$(docker_run_app "$new_image" python manage.py showmigrations --plan)" \
    || die "Could not get the list of migrations (showmigrations failed). Nothing was changed."
  # The plan always contains applied ([X]) or unapplied ([ ]) migrations; otherwise the output is unreadable.
  case "$plan" in
    *"[X]"*|*"[ ]"*) ;;
    *) die "The list of migrations is empty or unreadable: the check cannot count as successful. Nothing was changed." ;;
  esac
  pending="$(printf '%s' "$plan" | grep -F '[ ]' || true)"
  if [ -n "$pending" ]; then
    echo "$pending" >&2
    if [ "$ALLOW_MIGRATIONS" != "1" ]; then
      die "The new version contains migrations that have not been applied yet (see above).
An image rollback does not roll MySQL back. First create an RDS snapshot and check that the
migrations are compatible with the old version or that a way back through the snapshot is acceptable,
then start again with --allow-migrations. Nothing was changed." 2
    fi
    migrations="applied"
    warn "Migrations will be applied; the AUTOMATIC rollback is therefore disabled."
  fi

  log "Step 3/7: create the backup (code without .env*/certs/keys + image tag :rollback)"
  if [ -n "$cur_image" ]; then
    docker tag "$cur_image" "$WEB_IMAGE:rollback"
  else
    warn "web is not running: there is no image for a rollback."
    docker image rm "$WEB_IMAGE:rollback" >/dev/null 2>&1 || true
  fi
  # The old backup (may contain .env.production with outdated credentials) is replaced.
  rm -rf -- "$ROLLBACK_DIR"
  umask 077
  mkdir -p "$ROLLBACK_DIR"
  pack_code "$APP_DIR" | tar -C "$ROLLBACK_DIR" -xf -
  {
    echo "PREV_VERSION=$cur_version"
    echo "PREV_IMAGE_ID=$cur_image"
    echo "PREV_IMAGE_REF=$cur_ref"
    echo "NEW_VERSION=$new_version"
    echo "MIGRATIONS=$migrations"
    echo "CREATED=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  } > "$ROLLBACK_DIR/STATE"
  umask 022

  log "Step 4/7: pull the nginx/certbot images (pinned versions)"
  local nginx_changed=0
  nginx_files_differ "$APP_DIR" "$INCOMING" && nginx_changed=1
  # Take the images from the compose file of the NEW version (the compose file in APP_DIR is still the old one);
  # on error nothing has been switched.
  local img
  for img in $(grep -hE '^[[:space:]]+image: (nginx|certbot/certbot):' "$INCOMING/docker-compose.ec2.yml" | tr -d '\r' | awk '{print $2}' | sort -u); do
    docker pull "$img" || die "Image $img cannot be pulled; nothing was switched."
  done

  log "Step 5/7: switch over (replace the code, set the tag :latest, restart web)"
  sync_code "$INCOMING" "$APP_DIR"
  echo "$new_version" > "$APP_DIR/VERSION"
  docker tag "$new_image" "$WEB_IMAGE:latest"

  if ! switch_and_verify "$nginx_changed"; then
    warn "Update failed."
    if [ "$migrations" = "none" ]; then
      warn "Automatic rollback to version $cur_version."
      do_rollback || die "The rollback failed as well. Check manually: docker compose logs web" 3
      die "Update to $new_version failed and was rolled back to $cur_version." 4
    fi
    die "Update failed. New migrations were applied: NO automatic rollback.
See deploy/aws/RUNBOOK.md and docs/DEPLOYMENT.de.md (rollback with migrations)." 5
  fi

  log "Step 7/7: clean up (only after the checks succeeded)"
  docker image rm "$new_image" >/dev/null 2>&1 || true   # only the helper tag; the image stays as :latest/:$new_version
  docker image prune -f >/dev/null                        # only "dangling" images without a tag; :rollback stays
  rm -rf -- "$INCOMING"
  compose ps
  log "Done: version $new_version is running. Rollback if needed: bash $APP_DIR/deploy/rollback.sh"
}

# Steps 5-6: restart web, wait for healthy, re-create Nginx if needed, check the site.
switch_and_verify() {
  local nginx_changed="$1"
  compose up -d --no-build --no-deps --force-recreate web || return 1
  log "Step 6/7: wait for healthy and check HTTP/HTTPS"
  wait_web_healthy || return 1
  compose up -d --no-build || return 1             # remaining services (nginx/certbot) if the configuration changed
  if [ "$nginx_changed" = "1" ]; then
    compose up -d --no-build --no-deps --force-recreate nginx || return 1
  fi
  check_site || return 1
}

main "$@"
exit 0

#!/usr/bin/env bash
# Shared functions for deploy.sh and rollback.sh (loaded with "source", not started directly).
#
# Layout on the server (there is NO git repository on the server, the code arrives as an archive over SSH):
#   ~/Final-Project            working version (+ .env.production, certs/: the scripts do not touch them)
#   ~/Final-Project.incoming   new version uploaded by deploy/push.sh (the VERSION file = commit SHA)
#   ~/Final-Project.rollback   rollback point: code WITHOUT secrets + the STATE file; the image is the :rollback tag
#
# Variables for checking in a separate local environment (not needed on the server, the defaults are production):
#   DEPLOY_ENV_FILE, DEPLOY_COMPOSE_FILES, DEPLOY_HTTP_PORT, DEPLOY_HTTPS_PORT, DEPLOY_CURL_INSECURE,
#   DEPLOY_MYSQL_SSL, DEPLOY_DOCKER_RUN_ARGS, WEB_IMAGE

ENV_FILE="${DEPLOY_ENV_FILE:-.env.production}"
COMPOSE_FILES="${DEPLOY_COMPOSE_FILES:--f docker-compose.ec2.yml}"
HTTP_PORT="${DEPLOY_HTTP_PORT:-80}"
HTTPS_PORT="${DEPLOY_HTTPS_PORT:-443}"
export WEB_IMAGE="${WEB_IMAGE:-rental-housing-web}"
HEALTH_TIMEOUT="${DEPLOY_HEALTH_TIMEOUT:-240}"

# Path in the "native" form for docker (in Git Bash on Windows /c/... -> C:/...; unchanged on Linux).
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

log() { echo "==> $*"; }
warn() { echo "WARNING: $*" >&2; }
die() { echo "ERROR: $1" >&2; exit "${2:-1}"; }

# docker compose in the application directory (APP_DIR is set by the calling script).
# shellcheck disable=SC2086
compose() { (cd "$APP_DIR" && docker compose --env-file "$ENV_FILE" $COMPOSE_FILES "$@"); }

# A value from the env file without running the file as a script; an empty string if the key is absent
# (|| true: under set -e/pipefail a grep without matches must not silently end the script).
env_value() {
  { grep -E "^$1=" "$APP_DIR/$ENV_FILE" || true; } | head -n 1 | cut -d= -f2- | tr -d "'\""
}

# Top-level files that the scripts NEVER delete or overwrite:
# the environment secrets (.env*) and the certs directory (the public RDS CA).
# The Let's Encrypt certificates live in the letsencrypt Docker volume and these operations do not touch them.
is_preserved() {
  case "$1" in
    .env|.env.*|certs) return 0 ;;
    *) return 1 ;;
  esac
}

# Check that the directory looks like the application directory: protection against rm -rf on a wrong variable.
assert_app_dir() {
  local dir="$1"
  [ -n "$dir" ] && [ "$dir" != "/" ] && [ "$dir" != "$HOME" ] && [ -f "$dir/docker-compose.ec2.yml" ] \
    || die "Directory '$dir' does not look like the application directory (no docker-compose.ec2.yml)."
}

# An exact "snapshot" of the code without secrets and junk (the output is a tar on stdout).
# Not copied: .env*, certs, .git, local databases, MySQL data, keys, static files.
pack_code() {
  tar -C "$1" \
    --exclude='./.env' --exclude='./.env.*' --exclude='./certs' --exclude='./.git' \
    --exclude='./mysql_data' --exclude='./staticfiles' --exclude='./.ssh' \
    --exclude='*.sqlite3' --exclude='*.pem' --exclude='*.key' --exclude='*.ppk' \
    --exclude='id_rsa*' --exclude='id_ed25519*' --exclude='__pycache__' \
    -cf - .
}

# sync_code SOURCE TARGET: the target becomes an EXACT copy of the source (except the preserved
# files): extra files added by a failed version are deleted. rm creates "new" inodes,
# so a bash script that is already running and lies in the target keeps reading from the old file.
sync_code() {
  local src="$1" dst="$2" entry name
  assert_app_dir "$dst"
  [ -d "$src" ] || die "Source '$src' not found."
  for entry in "$dst"/* "$dst"/.[!.]* "$dst"/..?*; do
    { [ -e "$entry" ] || [ -L "$entry" ]; } || continue
    name="$(basename "$entry")"
    is_preserved "$name" && continue
    rm -rf -- "$entry"
  done
  pack_code "$src" | tar -C "$dst" -xf -
}

# Whether the Nginx files differ between two versions of the code (then the nginx container must be re-created).
nginx_files_differ() {
  local a="$1" b="$2" f
  for f in deploy/nginx/default.conf.template deploy/nginx/proxy_params_app; do
    cmp -s "$a/$f" "$b/$f" || return 0
  done
  return 1
}

# ID of the image of the running web container (empty if the container is not running).
running_web_image_id() {
  local cid
  cid="$(compose ps -q web 2>/dev/null | head -n 1 || true)"
  [ -n "$cid" ] || return 0
  docker inspect -f '{{.Image}}' "$cid" 2>/dev/null || true
}

# The name of the image web was started with (Config.Image): for an old version without image: in compose
# it is 'final-project-web', for a new one 'rental-housing-web:latest'. Needed so that a rollback brings the image back under
# the name that the compose file of the RESTORED version expects. Empty if web is not running.
running_web_image_ref() {
  local cid
  cid="$(compose ps -q web 2>/dev/null | head -n 1 || true)"
  [ -n "$cid" ] || return 0
  docker inspect -f '{{.Config.Image}}' "$cid" 2>/dev/null || true
}

# Run a one-off container from the image ($1) with the settings of the production web (env file, TLS to RDS).
# docker run --env-file does NOT strip the quotes from values ('...'), while docker compose does. In
# .env.production the password and SECRET_KEY are quoted, so we make a temporary copy without quotes
# (mode 600, deleted right after the run; the values are never printed).
# shellcheck disable=SC2086
docker_run_app() {
  local image="$1"; shift
  local tmp rc=0
  tmp="$(umask 077; mktemp)"
  local line key val
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      [A-Za-z_]*=\'*\') key="${line%%=*}"; val="${line#*=}"; val="${val#\'}"; val="${val%\'}"; line="$key=$val" ;;
      [A-Za-z_]*=\"*\") key="${line%%=*}"; val="${line#*=}"; val="${val#\"}"; val="${val%\"}"; line="$key=$val" ;;
    esac
    printf '%s\n' "$line"
  done < "$APP_DIR/$ENV_FILE" > "$tmp"
  docker run --rm --env-file "$(native "$tmp")" \
    -e USE_HTTPS=True -e DEBUG=False -e MYSQL=True \
    -e "MYSQL_SSL=${DEPLOY_MYSQL_SSL:-True}" -e MYSQL_SSL_CA=/run/certs/rds-ca.pem \
    -v "$(native "$APP_DIR/certs/rds-ca.pem"):/run/certs/rds-ca.pem:ro" \
    ${DEPLOY_DOCKER_RUN_ARGS:-} "$image" "$@" || rc=$?
  rm -f -- "$tmp"
  return "$rc"
}

# Waits until web becomes healthy (the healthcheck from docker-compose.ec2.yml). Fails on unhealthy,
# a crashed container or a timeout.
wait_web_healthy() {
  local cid state waited=0
  cid="$(compose ps -q web | head -n 1)"
  [ -n "$cid" ] || { warn "The web container was not found."; return 1; }
  while [ "$waited" -lt "$HEALTH_TIMEOUT" ]; do
    state="$(docker inspect -f '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid" 2>/dev/null || echo gone/none)"
    case "$state" in
      running/healthy) log "web healthy (${waited}s)"; return 0 ;;
      running/unhealthy|exited/*|dead/*|gone/*) warn "web is not ready: $state"; return 1 ;;
      # The old version (before this release) has no healthcheck in compose: we treat the container as working
      # if it stays alive steadily for 15 seconds; the real check is done by check_site (HTTP/HTTPS).
      running/none) if [ "$waited" -ge 15 ]; then log "web is running (no healthcheck is defined in this version)"; return 0; fi ;;
    esac
    sleep 3; waited=$((waited + 3))
  done
  warn "web did not become healthy within ${HEALTH_TIMEOUT}s."
  return 1
}

# curl checks through Nginx: HTTP -> redirect, HTTPS -> API, Swagger, OpenAPI schema.
# --resolve points the domain at this same server (independent of DNS and "hairpin" routing).
check_site() {
  local domain code url insecure="" attempt
  domain="$(env_value DOMAIN)"
  [ -n "$domain" ] || { warn "DOMAIN not found in $ENV_FILE."; return 1; }
  [ "${DEPLOY_CURL_INSECURE:-0}" = "1" ] && insecure="-k"
  for attempt in 1 2 3 4 5 6; do
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "Host: $domain" "http://127.0.0.1:$HTTP_PORT/" || true)"
    [ "$code" = "301" ] && break
    sleep 5
  done
  [ "$code" = "301" ] || { warn "HTTP: expected a 301 redirect, got '$code'."; return 1; }
  log "HTTP -> HTTPS redirect: 301"
  for url in "/api/v1/listings/?page_size=1" "/api/docs/" "/api/schema/"; do
    code=""
    for attempt in 1 2 3 4 5 6; do
      # shellcheck disable=SC2086
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 $insecure \
        --resolve "$domain:$HTTPS_PORT:127.0.0.1" "https://$domain:$HTTPS_PORT$url" || true)"
      [ "$code" = "200" ] && break
      sleep 5
    done
    [ "$code" = "200" ] || { warn "HTTPS $url: expected 200, got '$code'."; return 1; }
    log "HTTPS $url: 200"
  done
}

# Check the Nginx configuration of the new version in a one-off container (the production one is not touched).
# The template is processed by envsubst the same way the image's entrypoint does it.
nginx_config_test() {
  local src="$1" cid le_volume="" domain image
  domain="$(env_value DOMAIN)"
  cid="$(compose ps -q nginx | head -n 1 || true)"
  if [ -n "$cid" ]; then
    # Take the certificate volume from the running nginx; the image comes from the compose file of the new version.
    le_volume="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/etc/letsencrypt"}}{{.Name}}{{end}}{{end}}' "$cid")"
  fi
  image="$(grep -E '^[[:space:]]+image: nginx:' "$src/docker-compose.ec2.yml" | head -n 1 | awk '{print $2}')"
  [ -n "$le_volume" ] || { warn "Certificate volume not found: nginx -t skipped."; return 0; }
  docker run --rm --entrypoint sh \
    -e "DOMAIN=$domain" \
    -v "$(native "$src/deploy/nginx/default.conf.template"):/tmp/default.conf.template:ro" \
    -v "$(native "$src/deploy/nginx/proxy_params_app"):/etc/nginx/proxy_params_app:ro" \
    -v "$le_volume:/etc/letsencrypt:ro" \
    "$image" -c 'envsubst "\${DOMAIN}" < /tmp/default.conf.template > /etc/nginx/conf.d/default.conf && nginx -t'
}

# --- The STATE file of the rollback point -------------------------------------------------
state_get() { { grep -E "^$1=" "$ROLLBACK_DIR/STATE" || true; } | head -n 1 | cut -d= -f2-; }

# Roll back to the saved version: code from ROLLBACK_DIR + the :rollback image. Does NOT touch the database.
# If the new version applied migrations, the rollback stops: an image does not roll MySQL back.
do_rollback() {
  [ -f "$ROLLBACK_DIR/STATE" ] || die "No rollback point ($ROLLBACK_DIR/STATE). deploy.sh creates it before an update."
  docker image inspect "$WEB_IMAGE:rollback" >/dev/null 2>&1 \
    || die "No image $WEB_IMAGE:rollback: rollback is impossible. deploy.sh saves the image before an update."
  if [ "$(state_get MIGRATIONS)" = "applied" ]; then
    die "Version $(state_get NEW_VERSION) applied database migrations. An image rollback does NOT roll MySQL back, and the previous code
may be incompatible with the schema. The automatic rollback was stopped. A person makes the decision:
restore RDS from the snapshot (taken before the update) or release a new version with a fix." 2
  fi

  local before_nginx
  before_nginx="$(mktemp -d)"
  mkdir -p "$before_nginx/deploy/nginx"
  cp -f "$APP_DIR/deploy/nginx/default.conf.template" "$APP_DIR/deploy/nginx/proxy_params_app" "$before_nginx/deploy/nginx/" 2>/dev/null || true

  log "Restoring the code of version $(state_get PREV_VERSION) (.env* and certs are not touched)"
  sync_code "$ROLLBACK_DIR" "$APP_DIR"
  echo "$(state_get PREV_VERSION)" > "$APP_DIR/VERSION"

  log "Image $WEB_IMAGE:rollback -> $WEB_IMAGE:latest, restarting web without a build"
  docker tag "$WEB_IMAGE:rollback" "$WEB_IMAGE:latest"
  # The old compose file refers to the image under its former name (for example final-project-web):
  # we bring the same image back under that name. Hash identifiers are not touched.
  local prev_ref
  prev_ref="$(state_get PREV_IMAGE_REF)"
  case "$prev_ref" in
    ''|"$WEB_IMAGE"|"$WEB_IMAGE:latest"|sha256:*) ;;
    *[!a-z0-9_.:/-]*) ;;
    [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) ;;
    *) log "The image is also restored under its former name $prev_ref"; docker tag "$WEB_IMAGE:rollback" "$prev_ref" ;;
  esac
  compose up -d --no-build --no-deps --force-recreate web
  if nginx_files_differ "$before_nginx" "$APP_DIR"; then
    log "The Nginx configuration was different: re-creating nginx"
    compose up -d --no-build --no-deps --force-recreate nginx
  fi
  rm -rf -- "$before_nginx"

  wait_web_healthy || die "After the rollback web did not become healthy. See: docker compose logs web" 3
  check_site || die "After the rollback the site checks did not pass." 3
  log "Rollback done: version $(state_get PREV_VERSION) is running."
}

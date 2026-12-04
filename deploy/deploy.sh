#!/usr/bin/env bash
# Update der laufenden Anwendung auf dem Server (EC2). Auf dem Server gibt es KEIN Git-Repository:
# der neue Code kommt als Archiv per SSH (deploy/push.sh auf dem PC lädt ihn nach
# ~/Final-Project.incoming hoch und startet dieses Skript von dort).
#
# Aufruf (normalerweise über push.sh):
#   bash ~/Final-Project.incoming/deploy/deploy.sh [--allow-migrations] [--force]
#
# Ablauf: aktuelle Version erfassen -> neues Image bauen -> Prüfungen (check --deploy, Migrationen,
# OpenAPI, nginx -t) -> Rücksicherung (Code ohne Geheimnisse + Image-Tag :rollback) -> umschalten
# -> auf "healthy" warten -> HTTP/HTTPS prüfen -> bei Fehler automatischer Rollback.
#
# Neue Migrationen: Ein Image-Rollback setzt die Datenbank NICHT zurück. Gibt es neue Migrationen,
# bricht das Skript ab (vorher RDS-Snapshot anlegen, dann --allow-migrations). Danach ist der
# automatische Rollback aus Sicherheitsgründen abgeschaltet.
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
    *) die "Unbekannte Option: $arg (erlaubt: --allow-migrations, --force)" ;;
  esac
done

main() {
  command -v docker >/dev/null || die "docker nicht gefunden."
  assert_app_dir "$APP_DIR"
  [ -f "$APP_DIR/$ENV_FILE" ] || die "$APP_DIR/$ENV_FILE fehlt (zuerst deploy/make-env.sh)."
  [ -f "$INCOMING/VERSION" ] || die "Datei VERSION fehlt in $INCOMING: Hochladen über deploy/push.sh."
  [ "$INCOMING" != "$APP_DIR" ] || die "deploy.sh muss aus dem Verzeichnis mit der NEUEN Version laufen (~/Final-Project.incoming)."

  local plan cur_ref new_version cur_version cur_image new_image="$WEB_IMAGE:candidate" migrations="none" pending
  new_version="$(tr -d '[:space:]' < "$INCOMING/VERSION")"
  cur_version="$(tr -d '[:space:]' < "$APP_DIR/VERSION" 2>/dev/null || true)"
  cur_version="${cur_version:-unbekannt}"
  cur_image="$(running_web_image_id)"
  cur_ref="$(running_web_image_ref)"

  log "Aktuelle Version: $cur_version | neue Version: $new_version"
  log "Laufendes web-Image: ${cur_image:-keines (web läuft nicht)}"
  if [ "$cur_version" = "$new_version" ] && [ "$FORCE" != "1" ]; then
    log "Diese Version läuft bereits. Mit --force trotzdem neu ausrollen."
    exit 0
  fi

  log "Schritt 1/7: neues Image bauen ($WEB_IMAGE:$new_version), das laufende bleibt unberührt"
  docker build -t "$WEB_IMAGE:$new_version" -t "$new_image" "$(native "$INCOMING")"

  log "Schritt 2/7: Prüfungen mit dem NEUEN Image, vor dem Umschalten"
  docker_run_app "$new_image" python manage.py check --deploy --fail-level ERROR
  docker_run_app "$new_image" python manage.py makemigrations --check --dry-run
  docker_run_app "$new_image" python manage.py spectacular --validate --fail-on-warn --file /dev/null
  nginx_config_test "$INCOMING"
  # Сначала сам вывод (с проверкой кода возврата), потом поиск: иначе ошибка showmigrations
  # (например, БД недоступна) выглядела бы как «непримённых миграций нет».
  plan="$(docker_run_app "$new_image" python manage.py showmigrations --plan)" \
    || die "Не удалось получить список миграций (showmigrations завершился с ошибкой). Ничего не изменено."
  # В плане обязательно есть применённые ([X]) или непримённые ([ ]) миграции; иначе вывод нечитаем.
  case "$plan" in
    *"[X]"*|*"[ ]"*) ;;
    *) die "Список миграций пуст или нечитаем: проверка не может считаться успешной. Ничего не изменено." ;;
  esac
  pending="$(printf '%s' "$plan" | grep -F '[ ]' || true)"
  if [ -n "$pending" ]; then
    echo "$pending" >&2
    if [ "$ALLOW_MIGRATIONS" != "1" ]; then
      die "Die neue Version enthält noch nicht angewendete Migrationen (siehe oben).
Ein Image-Rollback setzt MySQL nicht zurück. Erst einen RDS-Snapshot anlegen und prüfen, dass die
Migrationen mit der alten Version kompatibel sind oder ein Rückweg über den Snapshot akzeptiert wird,
dann erneut mit --allow-migrations starten. Es wurde nichts verändert." 2
    fi
    migrations="applied"
    warn "Migrationen werden angewendet; der AUTOMATISCHE Rollback ist deshalb abgeschaltet."
  fi

  log "Schritt 3/7: Rücksicherung anlegen (Code ohne .env*/certs/Schlüssel + Image-Tag :rollback)"
  if [ -n "$cur_image" ]; then
    docker tag "$cur_image" "$WEB_IMAGE:rollback"
  else
    warn "web läuft nicht: es gibt kein Image für einen Rollback."
    docker image rm "$WEB_IMAGE:rollback" >/dev/null 2>&1 || true
  fi
  # Alte Sicherung (kann .env.production mit veralteten Zugangsdaten enthalten) wird ersetzt.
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

  log "Schritt 4/7: Images für nginx/certbot laden (fixierte Versionen)"
  local nginx_changed=0
  nginx_files_differ "$APP_DIR" "$INCOMING" && nginx_changed=1
  # Образы берём из compose-файла НОВОЙ версии (compose в APP_DIR ещё старый); при ошибке
  # ничего не переключено.
  local img
  for img in $(grep -hE '^[[:space:]]+image: (nginx|certbot/certbot):' "$INCOMING/docker-compose.ec2.yml" | tr -d '\r' | awk '{print $2}' | sort -u); do
    docker pull "$img" || die "Image $img nicht ladbar; nichts wurde umgeschaltet."
  done

  log "Schritt 5/7: umschalten (Code ersetzen, Tag :latest setzen, web neu starten)"
  sync_code "$INCOMING" "$APP_DIR"
  echo "$new_version" > "$APP_DIR/VERSION"
  docker tag "$new_image" "$WEB_IMAGE:latest"

  if ! switch_and_verify "$nginx_changed"; then
    warn "Update fehlgeschlagen."
    if [ "$migrations" = "none" ]; then
      warn "Automatischer Rollback auf Version $cur_version."
      do_rollback || die "Rollback ebenfalls fehlgeschlagen. Manuell prüfen: docker compose logs web" 3
      die "Update auf $new_version fehlgeschlagen und zurückgerollt auf $cur_version." 4
    fi
    die "Update fehlgeschlagen. Neue Migrationen wurden angewendet: KEIN automatischer Rollback.
Siehe deploy/aws/RUNBOOK.md und docs/DEPLOYMENT.de.md (Rollback bei Migrationen)." 5
  fi

  log "Schritt 7/7: Aufräumen (erst nach erfolgreichen Prüfungen)"
  docker image rm "$new_image" >/dev/null 2>&1 || true   # nur das Hilfs-Tag; Image bleibt als :latest/:$new_version
  docker image prune -f >/dev/null                        # nur "dangling" Images ohne Tag; :rollback bleibt
  rm -rf -- "$INCOMING"
  compose ps
  log "Fertig: Version $new_version läuft. Rollback bei Bedarf: bash $APP_DIR/deploy/rollback.sh"
}

# Schritt 5-6: web neu starten, auf healthy warten, Nginx ggf. neu erzeugen, Seite prüfen.
switch_and_verify() {
  local nginx_changed="$1"
  compose up -d --no-build --no-deps --force-recreate web || return 1
  log "Schritt 6/7: auf healthy warten und HTTP/HTTPS prüfen"
  wait_web_healthy || return 1
  compose up -d --no-build || return 1             # übrige Dienste (nginx/certbot) bei geänderter Konfiguration
  if [ "$nginx_changed" = "1" ]; then
    compose up -d --no-build --no-deps --force-recreate nginx || return 1
  fi
  check_site || return 1
}

main "$@"
exit 0

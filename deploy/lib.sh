#!/usr/bin/env bash
# Gemeinsame Funktionen für deploy.sh und rollback.sh (wird mit "source" geladen, nicht direkt gestartet).
#
# Устройство на сервере (на сервере НЕТ git-репозитория, код приезжает архивом по SSH):
#   ~/Final-Project            рабочая версия (+ .env.production, certs/: их скрипты не трогают)
#   ~/Final-Project.incoming   новая версия, загруженная deploy/push.sh (файл VERSION = commit SHA)
#   ~/Final-Project.rollback   точка отката: код БЕЗ секретов + файл STATE; образ — тег :rollback
#
# Переменные для проверки в отдельном локальном окружении (на сервере не нужны, по умолчанию боевые):
#   DEPLOY_ENV_FILE, DEPLOY_COMPOSE_FILES, DEPLOY_HTTP_PORT, DEPLOY_HTTPS_PORT, DEPLOY_CURL_INSECURE,
#   DEPLOY_MYSQL_SSL, DEPLOY_DOCKER_RUN_ARGS, WEB_IMAGE

ENV_FILE="${DEPLOY_ENV_FILE:-.env.production}"
COMPOSE_FILES="${DEPLOY_COMPOSE_FILES:--f docker-compose.ec2.yml}"
HTTP_PORT="${DEPLOY_HTTP_PORT:-80}"
HTTPS_PORT="${DEPLOY_HTTPS_PORT:-443}"
export WEB_IMAGE="${WEB_IMAGE:-rental-housing-web}"
HEALTH_TIMEOUT="${DEPLOY_HEALTH_TIMEOUT:-240}"

# Путь в «родном» виде для docker (в Git Bash на Windows /c/... -> C:/...; на Linux без изменений).
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

log() { echo "==> $*"; }
warn() { echo "ВНИМАНИЕ: $*" >&2; }
die() { echo "ОШИБКА: $1" >&2; exit "${2:-1}"; }

# docker compose в каталоге приложения (APP_DIR задаёт вызывающий скрипт).
# shellcheck disable=SC2086
compose() { (cd "$APP_DIR" && docker compose --env-file "$ENV_FILE" $COMPOSE_FILES "$@"); }

# Значение из env-файла без выполнения файла как скрипта; пустая строка, если ключа нет
# (|| true: под set -e/pipefail grep без совпадений не должен молча завершать скрипт).
env_value() {
  { grep -E "^$1=" "$APP_DIR/$ENV_FILE" || true; } | head -n 1 | cut -d= -f2- | tr -d "'\""
}

# Файлы верхнего уровня, которые скрипты НИКОГДА не удаляют и не перезаписывают:
# секреты окружения (.env*) и каталог certs (публичный CA RDS).
# Сертификаты Let's Encrypt лежат в Docker-томе letsencrypt и этих операций не касаются.
is_preserved() {
  case "$1" in
    .env|.env.*|certs) return 0 ;;
    *) return 1 ;;
  esac
}

# Проверка, что каталог похож на каталог приложения: защита от rm -rf по ошибочной переменной.
assert_app_dir() {
  local dir="$1"
  [ -n "$dir" ] && [ "$dir" != "/" ] && [ "$dir" != "$HOME" ] && [ -f "$dir/docker-compose.ec2.yml" ] \
    || die "Каталог '$dir' не похож на каталог приложения (нет docker-compose.ec2.yml)."
}

# Точный «слепок» кода без секретов и мусора (на выходе — tar в stdout).
# Не копируются: .env*, certs, .git, локальные базы, данные MySQL, ключи, статика.
pack_code() {
  tar -C "$1" \
    --exclude='./.env' --exclude='./.env.*' --exclude='./certs' --exclude='./.git' \
    --exclude='./mysql_data' --exclude='./staticfiles' --exclude='./.ssh' \
    --exclude='*.sqlite3' --exclude='*.pem' --exclude='*.key' --exclude='*.ppk' \
    --exclude='id_rsa*' --exclude='id_ed25519*' --exclude='__pycache__' \
    -cf - .
}

# sync_code ИСТОЧНИК ПРИЁМНИК: приёмник становится ТОЧНОЙ копией источника (кроме сохраняемых
# файлов): лишние файлы, добавленные неудачной версией, удаляются. rm создаёт «новые» inode,
# поэтому уже запущенный bash-скрипт, лежащий в приёмнике, дочитывается из старого файла.
sync_code() {
  local src="$1" dst="$2" entry name
  assert_app_dir "$dst"
  [ -d "$src" ] || die "Источник '$src' не найден."
  for entry in "$dst"/* "$dst"/.[!.]* "$dst"/..?*; do
    { [ -e "$entry" ] || [ -L "$entry" ]; } || continue
    name="$(basename "$entry")"
    is_preserved "$name" && continue
    rm -rf -- "$entry"
  done
  pack_code "$src" | tar -C "$dst" -xf -
}

# Изменились ли файлы Nginx между двумя версиями кода (тогда контейнер nginx нужно пересоздать).
nginx_files_differ() {
  local a="$1" b="$2" f
  for f in deploy/nginx/default.conf.template deploy/nginx/proxy_params_app; do
    cmp -s "$a/$f" "$b/$f" || return 0
  done
  return 1
}

# ID образа работающего контейнера web (пусто, если контейнер не запущен).
running_web_image_id() {
  local cid
  cid="$(compose ps -q web 2>/dev/null | head -n 1 || true)"
  [ -n "$cid" ] || return 0
  docker inspect -f '{{.Image}}' "$cid" 2>/dev/null || true
}

# Имя образа, которым запущен web (Config.Image): у старой версии без image: в compose это
# 'final-project-web', у новой 'rental-housing-web:latest'. Нужно, чтобы откат вернул образ под
# именем, которое ждёт compose-файл ВОССТАНАВЛИВАЕМОЙ версии. Пусто, если web не запущен.
running_web_image_ref() {
  local cid
  cid="$(compose ps -q web 2>/dev/null | head -n 1 || true)"
  [ -n "$cid" ] || return 0
  docker inspect -f '{{.Config.Image}}' "$cid" 2>/dev/null || true
}

# Запуск одноразового контейнера из образа ($1) с настройками боевого web (env-файл, TLS к RDS).
# docker run --env-file НЕ снимает кавычки со значений ('...'), а docker compose снимает. В
# .env.production пароль и SECRET_KEY в кавычках, поэтому делаем временную копию без кавычек
# (права 600, удаляется сразу после запуска; значения нигде не печатаются).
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

# Ждёт, пока web станет healthy (healthcheck из docker-compose.ec2.yml). Ошибка при unhealthy,
# падении контейнера или таймауте.
wait_web_healthy() {
  local cid state waited=0
  cid="$(compose ps -q web | head -n 1)"
  [ -n "$cid" ] || { warn "Контейнер web не найден."; return 1; }
  while [ "$waited" -lt "$HEALTH_TIMEOUT" ]; do
    state="$(docker inspect -f '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid" 2>/dev/null || echo gone/none)"
    case "$state" in
      running/healthy) log "web healthy (${waited}s)"; return 0 ;;
      running/unhealthy|exited/*|dead/*|gone/*) warn "web не готов: $state"; return 1 ;;
      # У старой версии (до этого релиза) healthcheck в compose нет: считаем контейнер рабочим,
      # если он стабильно живёт 15 секунд; настоящую проверку делает check_site (HTTP/HTTPS).
      running/none) if [ "$waited" -ge 15 ]; then log "web работает (healthcheck в этой версии не задан)"; return 0; fi ;;
    esac
    sleep 3; waited=$((waited + 3))
  done
  warn "web не стал healthy за ${HEALTH_TIMEOUT}s."
  return 1
}

# curl-проверки через Nginx: HTTP -> редирект, HTTPS -> API, Swagger, OpenAPI-схема.
# --resolve направляет домен на этот же сервер (не зависит от DNS и «hairpin»-маршрутизации).
check_site() {
  local domain code url insecure="" attempt
  domain="$(env_value DOMAIN)"
  [ -n "$domain" ] || { warn "DOMAIN не найден в $ENV_FILE."; return 1; }
  [ "${DEPLOY_CURL_INSECURE:-0}" = "1" ] && insecure="-k"
  for attempt in 1 2 3 4 5 6; do
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "Host: $domain" "http://127.0.0.1:$HTTP_PORT/" || true)"
    [ "$code" = "301" ] && break
    sleep 5
  done
  [ "$code" = "301" ] || { warn "HTTP: ожидался редирект 301, получен '$code'."; return 1; }
  log "HTTP -> HTTPS редирект: 301"
  for url in "/api/v1/listings/?page_size=1" "/api/docs/" "/api/schema/"; do
    code=""
    for attempt in 1 2 3 4 5 6; do
      # shellcheck disable=SC2086
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 $insecure \
        --resolve "$domain:$HTTPS_PORT:127.0.0.1" "https://$domain:$HTTPS_PORT$url" || true)"
      [ "$code" = "200" ] && break
      sleep 5
    done
    [ "$code" = "200" ] || { warn "HTTPS $url: ожидался 200, получен '$code'."; return 1; }
    log "HTTPS $url: 200"
  done
}

# Проверка конфигурации Nginx новой версии в одноразовом контейнере (боевой не трогаем).
# Шаблон обрабатывается envsubst так же, как это делает entrypoint образа.
nginx_config_test() {
  local src="$1" cid le_volume="" domain image
  domain="$(env_value DOMAIN)"
  cid="$(compose ps -q nginx | head -n 1 || true)"
  if [ -n "$cid" ]; then
    # Том с сертификатами берём у работающего nginx; образ — из compose-файла новой версии.
    le_volume="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/etc/letsencrypt"}}{{.Name}}{{end}}{{end}}' "$cid")"
  fi
  image="$(grep -E '^[[:space:]]+image: nginx:' "$src/docker-compose.ec2.yml" | head -n 1 | awk '{print $2}')"
  [ -n "$le_volume" ] || { warn "Том с сертификатами не найден: nginx -t пропущен."; return 0; }
  docker run --rm --entrypoint sh \
    -e "DOMAIN=$domain" \
    -v "$(native "$src/deploy/nginx/default.conf.template"):/tmp/default.conf.template:ro" \
    -v "$(native "$src/deploy/nginx/proxy_params_app"):/etc/nginx/proxy_params_app:ro" \
    -v "$le_volume:/etc/letsencrypt:ro" \
    "$image" -c 'envsubst "\${DOMAIN}" < /tmp/default.conf.template > /etc/nginx/conf.d/default.conf && nginx -t'
}

# --- Файл STATE точки отката -------------------------------------------------
state_get() { { grep -E "^$1=" "$ROLLBACK_DIR/STATE" || true; } | head -n 1 | cut -d= -f2-; }

# Откат до сохранённой версии: код из ROLLBACK_DIR + образ :rollback. Базу НЕ трогает.
# Если новая версия применяла миграции, откат остановится: образ не откатывает MySQL.
do_rollback() {
  [ -f "$ROLLBACK_DIR/STATE" ] || die "Нет точки отката ($ROLLBACK_DIR/STATE). Она создаётся deploy.sh перед обновлением."
  docker image inspect "$WEB_IMAGE:rollback" >/dev/null 2>&1 \
    || die "Нет образа $WEB_IMAGE:rollback: откат невозможен. Образ сохраняет deploy.sh перед обновлением."
  if [ "$(state_get MIGRATIONS)" = "applied" ]; then
    die "Версия $(state_get NEW_VERSION) применила миграции БД. Откат образа НЕ откатывает MySQL, а предыдущий код
может быть несовместим со схемой. Автоматический откат остановлен. Решение принимает человек:
восстановление RDS из снимка (сделанного перед обновлением) или новая версия с исправлением." 2
  fi

  local before_nginx
  before_nginx="$(mktemp -d)"
  mkdir -p "$before_nginx/deploy/nginx"
  cp -f "$APP_DIR/deploy/nginx/default.conf.template" "$APP_DIR/deploy/nginx/proxy_params_app" "$before_nginx/deploy/nginx/" 2>/dev/null || true

  log "Код версии $(state_get PREV_VERSION) восстанавливается (.env* и certs не трогаем)"
  sync_code "$ROLLBACK_DIR" "$APP_DIR"
  echo "$(state_get PREV_VERSION)" > "$APP_DIR/VERSION"

  log "Образ $WEB_IMAGE:rollback -> $WEB_IMAGE:latest, перезапуск web без сборки"
  docker tag "$WEB_IMAGE:rollback" "$WEB_IMAGE:latest"
  # Старый compose-файл ссылается на образ под прежним именем (например final-project-web):
  # возвращаем под ним тот же образ. Хеш-идентификаторы не трогаем.
  local prev_ref
  prev_ref="$(state_get PREV_IMAGE_REF)"
  case "$prev_ref" in
    ''|"$WEB_IMAGE"|"$WEB_IMAGE:latest"|sha256:*) ;;
    *[!a-z0-9_.:/-]*) ;;
    [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) ;;
    *) log "Образ также возвращается под прежним именем $prev_ref"; docker tag "$WEB_IMAGE:rollback" "$prev_ref" ;;
  esac
  compose up -d --no-build --no-deps --force-recreate web
  if nginx_files_differ "$before_nginx" "$APP_DIR"; then
    log "Конфигурация Nginx отличалась: пересоздаю nginx"
    compose up -d --no-build --no-deps --force-recreate nginx
  fi
  rm -rf -- "$before_nginx"

  wait_web_healthy || die "После отката web не стал healthy. Смотрите: docker compose logs web" 3
  check_site || die "После отката проверки сайта не прошли." 3
  log "Откат выполнен: работает версия $(state_get PREV_VERSION)."
}

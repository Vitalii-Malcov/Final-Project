# План безопасного обновления AWS (6 замечаний: миграции bookings 0007-0008 и listings 0005)

Выполнять только после отдельного подтверждения владельца проекта. Этот файл описывает порядок; сам по себе ничего не запускает. Профиль AWS CLI `rental`, регион `eu-central-1`. На Git Bash перед командами с путями: `export MSYS_NO_PATHCONV=1`. Идентификаторы аккаунта и ресурсов в репозиторий не записываются.

## Что меняется в базе
- `bookings.0007`: колонка `cancelled_by`, все отменённые брони получают `tenant`, два CHECK.
- `bookings.0008`: только подпись статуса (изменение choices, SQL не выполняется).
- `listings.0005`: колонки фильтров в `search_history`, `keyword` может быть пустым, три CHECK.
- Миграции только добавляют; данные не удаляются. Применяются автоматически при старте контейнера `web` (`migrate --noinput`), `deploy.sh` без `--allow-migrations` останавливается и ничего не меняет.

## Совместимость кода и схемы (проверено на локальной копии MySQL)
- **Старый код на новой схеме не работает:** отмена брони даёт `IntegrityError: Check constraint 'booking_cancelled_by_consistent' is violated` (500). Поиск продолжает работать.
- **Старый код на схеме после отката работает:** на копии с данными (187 броней) после `migrate listings 0004` и `migrate bookings 0006` схема таблиц `bookings`, `search_history` и `django_migrations` совпала с схемой, созданной кодом `cb5a47c` (сравнение `mysqldump --no-data`, различий нет); старый код отменил бронь и записал поиск. Повторный `migrate` новым кодом прошёл, отменённые брони получили `tenant`.
- Вывод: откат образа допустим только вместе с откатом схемы (вариант A) или восстановлением снимка (вариант B).

## Перед обновлением
1. `aws login --profile rental` (сессия истекает; вход в браузере), затем `aws sts get-caller-identity --profile rental`.
2. Предпроверка без изменений: EC2 `running`, RDS `available`, свободное место `df -h /`, память `free -m`, `docker compose ps`, `cat ~/Final-Project/VERSION`, `docker compose exec web python manage.py showmigrations bookings listings`, число записей, срок сертификата (до 2027-03-03).
3. SSH: правило группы безопасности EC2 открыто только для одного IP. Если IP сменился, владелец решает, добавить ли правило `/32` для текущего адреса (изменение ресурса, без согласования не делается), затем убрать старое.
4. Локально: `python manage.py test`, `makemigrations --check --dry-run`, `spectacular --validate --fail-on-warn`, `bash postman/run-newman.sh`.

## Резервное копирование
Снимок RDS (создаёт владелец или с его разрешения; тегов не ставить: у пользователя нет `rds:AddTagsToResource`):
```bash
aws rds create-db-snapshot --db-instance-identifier rental-houssing-db \
  --db-snapshot-identifier rental-houssing-db-pre-teacher-fixes-20261208 --profile rental --region eu-central-1
aws rds wait db-snapshot-available --db-snapshot-identifier rental-houssing-db-pre-teacher-fixes-20261208 --profile rental --region eu-central-1
aws rds describe-db-snapshots --db-snapshot-identifier rental-houssing-db-pre-teacher-fixes-20261208 \
  --query 'DBSnapshots[0].[Status,SnapshotCreateTime,AllocatedStorage]' --output text --profile rental --region eu-central-1
```
Обновляться только при статусе `available`.

Код и образ: `deploy.sh` сам сохраняет точку отката (`~/Final-Project.rollback` без `.env*`/certs/ключей, образ `:rollback`, файл `STATE`). Дополнительно на сервере перед запуском:
```bash
cat ~/Final-Project/VERSION; docker images --digests | grep -E 'rental-housing-web|final-project-web'
docker compose ps; docker image inspect rental-housing-web:latest --format '{{.Id}}'
install -d -m 700 ~/pre-update-backup && cp -p ~/Final-Project/.env.production ~/pre-update-backup/   # только на сервере, права 600/700
```
Секреты не копируются в Git и общедоступные каталоги.

## Окно обслуживания
Новые записи между снимком и миграцией теряются только при восстановлении из снимка (вариант B). Поэтому: предупредить пользователей, снимок сделать непосредственно перед `push.sh`, на время снимка по желанию остановить Nginx (`docker compose stop nginx`) и запустить его снова (`docker compose start nginx`) сразу после статуса `available`, обновление начинать без пауз.

## Обновление
```bash
DEPLOY_HOST=ubuntu@<elastic-ip> GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false \
  bash deploy/push.sh --allow-migrations
```
`deploy.sh` соберёт новый образ, проверит его (`check --deploy --fail-level ERROR`, `makemigrations --check`, `spectacular --validate`, `nginx -t`), сохранит точку отката, переключит web (миграции применятся при старте) и проверит healthcheck и сайт. Автоматический откат при миграциях отключён.

## Проверки после обновления (без полной коллекции Postman)
Не запускать на production полную изменяющую данные коллекцию Postman. Разрешены чтение и демо-аккаунты:
- `docker compose ps` (web healthy, nginx, certbot), логи `docker compose logs --tail=100 web nginx` без 500 и Traceback.
- `showmigrations`: `bookings 0007, 0008`, `listings 0005` отмечены `[X]`; число пользователей, объявлений, броней, отзывов не уменьшилось (сравнить с предпроверкой).
- HTTPS и редирект: `curl -I https://<домен>/`, Swagger `/api/docs/`, ReDoc `/api/redoc/`, схема `/api/schema/` (должна содержать `cancelled_by`), Django Admin `/admin/login/`.
- JWT: вход `tenant01` и `landlord01` (пароли из `~/.ssh/rental-demo-credentials.json`), `GET auth/me/`.
- Новые правила под демо-аккаунтами в Swagger: отмена владельцем будущей подтверждённой брони (`cancelled_by: landlord`), pending-отмена владельцем → 409 `Use reject for pending requests.`, бронь через 366 дней → 400, отзыв на «Quiet studio for the review period demo» → 409 (только если демо-данные пересозданы `seed_demo`; иначе выбрать завершённый давний заезд), `GET listings/?city=Berlin` и затем `listings/searches/my/` показывает фильтры. Каждый поиск с критерием пишет строку в историю: допустимо, но здоровый чек без критериев — `?page_size=1`.
- Throttling: с несуществующим email 6+ запросов на `auth/login/` подряд; на сервере раньше сработает Nginx (5/мин, burst 5: ответ 429 без JSON Django). Формат ответа Django с `Retry-After` показывать локально. Не блокировать демо-аккаунты.

## Откат
`rollback.sh` при `MIGRATIONS=applied` в `~/Final-Project.rollback/STATE` **всегда отказывается** откатывать образ: защита от старого кода на новой схеме. Снимать её можно только после того, как схема приведена в соответствие. Последовательность ниже собрана по скриптам; схемная часть (шаги 1-2) проверена локально, сами `rollback.sh` и редактирование STATE на сервере **не проверялись**.

**Вариант A: откат схемы миграциями (данные сохраняются, кроме `cancelled_by`).**
1. `docker compose stop web` (новый код не должен работать на меняющейся схеме).
2. НОВЫМ образом (он ещё `:latest`, только в нём есть файлы миграций): `docker compose run --rm --no-deps web python manage.py migrate listings 0004` и `... migrate bookings 0006`. Фильтры поиска копируются в `search_history_filters_archive`, колонка `cancelled_by` удаляется (кто отменил, восстановить нельзя).
3. Убедиться, что схема старая: `showmigrations bookings listings` (последние `[ ]` на 0007, 0008 и 0005). Только после этого снять защиту: `sed -i 's/^MIGRATIONS=.*/MIGRATIONS=none/' ~/Final-Project.rollback/STATE`.
4. `bash deploy/rollback.sh` (вернёт код и образ `:rollback`, проверит healthcheck и сайт).
5. Повторное обновление: `migrate` вернёт фильтры из архива; `cancelled_by` у отменённых броней станет `tenant`.

**Вариант B: восстановление из снимка.** Восстановление создаёт НОВЫЙ экземпляр RDS с новым адресом: создавать его только с разрешения владельца (платный ресурс в рамках кредитов). Затем исправить `MYSQL_HOST` в `.env.production` на сервере, выставить `MIGRATIONS=none` в STATE и выполнить `bash deploy/rollback.sh`. Записанные после снимка данные теряются.

## Лимиты
Nginx строже Django на входе (5/мин, burst 5 на IP против 10/мин на email и 30/мин на IP в Django). Счётчики Django у каждого воркера свои (на сервере 2 воркера), общий ограничитель — Nginx. Redis и другие сервисы не используются по решению владельца проекта.

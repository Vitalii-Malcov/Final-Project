# Rental Housing API

Back-end приложения для аренды жилья (финальный проект курса Python Backend Developer).
Объявления, поиск и фильтрация, регистрация с ролями, бронирование, отзывы и рейтинги,
история поиска и просмотров. Упаковано в Docker, запускается одной командой.

## Стек

Python 3.14, Django 6.1, Django REST Framework, SimpleJWT (JWT + blacklist), MySQL 8.4,
django-environ, gunicorn, WhiteNoise, drf-spectacular (OpenAPI 3, Swagger UI, ReDoc), Docker / docker-compose.

> Ответы API (ошибки, сообщения) и документация OpenAPI — на английском, комментарии в коде — на русском и немецком.

## Документация API (Swagger / ReDoc)

Публичная версия (AWS EC2, HTTPS):

| Что | Ссылка |
|---|---|
| **Swagger UI** (интерактивно, с кнопкой Authorize) | https://3-77-211-172.sslip.io/api/docs/ |
| **ReDoc** (удобное чтение) | https://3-77-211-172.sslip.io/api/redoc/ |
| **OpenAPI-схема** (YAML; JSON: `?format=json`) | https://3-77-211-172.sslip.io/api/schema/ |

Главная страница `/` перенаправляет на Swagger UI. Локально те же адреса: `http://localhost:8000/api/docs/`,
`/api/redoc/`, `/api/schema/`. Страницы документации открыты без токена; сами защищённые эндпоинты — нет.
Swagger UI и ReDoc отдаются из локальных статических файлов (`drf-spectacular-sidecar`), внешние CDN не нужны.

Как попробовать защищённые эндпоинты в Swagger UI:
1. `POST /api/v1/auth/register/` (или используйте готовый аккаунт), затем `POST /api/v1/auth/login/`.
2. Скопируйте значение `access` из ответа.
3. Нажмите **Authorize**, вставьте **только токен** (префикс `Bearer ` Swagger добавит сам) и подтвердите.
   Токен живёт 30 минут, обновить его можно через `POST /api/v1/auth/refresh/`.
   Токен намеренно **не сохраняется в браузере** (нет `localStorage`): после перезагрузки страницы Authorize нужно повторить.

Эндпоинты разбиты на группы: Authentication, Users, Listings, Search, Bookings, Reviews. У каждого описаны
параметры (фильтры, поиск, сортировка, пагинация), тело запроса, ответы и коды ошибок.

Проверка и экспорт схемы:

```powershell
python manage.py spectacular --validate --fail-on-warn --file openapi.yml
```

> Публичные ссылки действуют, пока работает сервер; после остановки инфраструктуры
> (см. `deploy/aws/RUNBOOK.md`) они перестанут открываться.

## Структура проекта

```
config/                 settings.py, urls.py (admin/ и api/v1/), wsgi.py
apps/
  routers.py            все маршруты API в одном месте
  core/                 абстрактные модели (UUIDv7, timestamps), пагинация, права доступа,
                        JWT-middleware, JSON-обработчики 404/500. Своих таблиц нет
  users/                модель User (вход по email), роли, регистрация/login/logout/me
  listings/             объявления, поиск и фильтры, просмотры, история поиска
  bookings/             бронирование, подтверждение, отмена
  reviews/              отзывы и рейтинги
Dockerfile, docker-compose.yml, .env.example, requirements.txt
```

В каждом приложении: `models`, `serializers`, `views`, `urls`, `admin`, `tests`.
Views написаны на `APIView` и generic-классах DRF (не ViewSet).

## База данных (MySQL)

Первичные ключи везде UUID версии 7 (растут со временем, удобны для индексов InnoDB).

| Таблица | Назначение | Ключевое |
|---|---|---|
| `users` | пользователи | `email` уникален, роли — группы Django (`groups`), пароль хранится хешем |
| `listings` | объявления | FK `owner`; индекс по `city`; составные `(is_active, price)`, `(is_active, rooms)`; индекс `housing_type`; цена `DECIMAL(10,2)` |
| `listing_views` | каждый просмотр авторизованным пользователем = одна строка (история) | FK `listing`, FK `user` (SET_NULL) |
| `search_history` | одно ключевое слово = одна строка | индекс по `keyword`, FK `user` (NULL) |
| `bookings` | брони | FK `listing` и `tenant` с `PROTECT`; `price_per_night` фиксируется при создании; `total_price` вычисляется (цена × ночи) и не хранится; `CHECK (end_date > start_date)` |
| `reviews` | отзывы | OneToOne `booking` (`PROTECT`): один отзыв на проживание; автор и объявление берутся из брони, отдельных полей нет; `CHECK (rating BETWEEN 1 AND 5)` |

CHECK-ограничения (дублируют валидаторы Python на уровне БД, чтобы прямой INSERT тоже не прошёл):
`listing_price_gte_1`, `listing_rooms_1_50`, `listing_title_min_5`, `listing_description_min_20`,
`listing_description_max_5000`, `listing_city_not_empty`, `listing_address_not_empty`,
`listing_housing_type_valid`, `booking_end_after_start`, `booking_price_per_night_gte_1`,
`booking_status_valid`, `review_rating_1_5`, `review_comment_not_empty`, `review_comment_max_2000`,
`search_keyword_not_empty`, `user_email_not_empty`.

Удаление защищено `PROTECT`: объявление и пользователя с бронями удалить нельзя, бронь с отзывом тоже.
Объявление скрывают через `toggle-status`, пользователя деактивируют (см. «Пользователи»).

Статистика объявления (`views_count`, `reviews_count`, `avg_rating`) не хранится, а считается
подзапросами (`Listing.objects.with_stats()`). Подзапросы, а не JOIN, чтобы счётчики просмотров
и отзывов не умножались друг на друга. Без отзывов `avg_rating = null`.

Популярность считает **уникальных пользователей**, а не строки: `views_count` и популярные поисковые
запросы — это `COUNT(DISTINCT user)`, иначе один человек обновлением страницы поднимал бы объявление
в топ. Каждый просмотр авторизованным пользователем хранится как история, поэтому повторные просмотры
одного человека популярность не накручивают. Просмотр владельцем своего объявления и анонимные
просмотры не записываются.

## Роли и права

Роль — это стандартная группа `django.contrib.auth.models.Group` (`tenant`, `landlord`), а права —
стандартные model permissions, выданные группам. Пользователь может состоять **в обеих группах**:
арендодатель, который тоже снимает жильё, не нуждается во втором аккаунте.

| Группа | Права | Что даёт |
|---|---|---|
| `landlord` | `listings.add_listing`, `listings.change_listing`, `listings.delete_listing`, `bookings.change_booking` | создавать, править, удалять и скрывать свои объявления; смотреть заявки, подтверждать и отклонять |
| `tenant` | `bookings.add_booking`, `reviews.add_review` | бронировать, отменять и смотреть свои брони; писать отзывы |

Группы и права создаёт миграция `users/0002_create_role_groups` (она сама создаёт model permissions
нужных приложений, потому что штатный сигнал `post_migrate` срабатывает позже всех миграций, а на чистой
базе в этот момент прав ещё нет). Миграция `0003` перенесла старое поле `role` в группы, `0004` удалила поле.
Права можно менять в админке (Группы) без правки кода.

| Действие | Аноним | Нужное право | Дополнительно |
|---|:-:|---|---|
| Регистрация, вход, просмотр и поиск объявлений, отзывы (чтение) | ✔ | — | |
| Создать объявление | — | `listings.add_listing` | владелец берётся из токена |
| Править / удалить / скрыть объявление | — | `change_listing` / `delete_listing` / `change_listing` | только владелец объявления |
| Создать бронь, отменить свою, смотреть свои брони | — | `bookings.add_booking` | нельзя бронировать своё жильё (400) |
| Заявки на мои объявления, подтвердить / отклонить | — | `bookings.change_booking` | только владелец объявления |
| Написать отзыв | — | `reviews.add_review` | только после завершённого проживания |

Права проверяет `user.has_perm(...)` по базе данных, а не роль из токена: если администратор забрал право у группы,
это действует сразу, не дожидаясь окончания жизни access-токена. Суперпользователь проходит все проверки.
Роли в токене (`roles`) нужны только фронтенду для выбора интерфейса.

Роли при регистрации: поле `roles` (список), по умолчанию `["tenant"]`, можно `["tenant", "landlord"]`.
Добавить роль позже: `POST auth/me/roles/ {"role": "landlord"}` (повтор безопасен). Новые права
вступают в силу сразу, а `roles` в уже выданном токене обновится после refresh или нового входа.

## Защита маршрутов

Защита двухуровневая:

1. **Middleware** `apps.core.middleware.JWTProtectedRoutesMiddleware`: требует валидный access-токен
   на приватных путях (`auth/me/`, `auth/logout/`, `bookings/...`, `listings/my/`,
   `listings/searches/my/`) и на любой изменяющий запрос (POST/PUT/PATCH/DELETE) под `/api/v1/`.
   Публичны только `auth/register|login|refresh/`. Иначе ответ 401.
2. **permission_classes** (`apps/core/permissions.py`): `IsLandlord`, `IsTenant`, `CanManageBookings`,
   `IsLandlordOrReadOnly`, `IsTenantOrReadOnly`, `IsOwnerOrReadOnly`. Каждый проверяет конкретное
   право через `has_perm` (см. таблицу выше); `IsOwnerOrReadOnly` дополнительно проверяет владельца объекта.

JWT: access 30 минут, refresh 7 дней, с ротацией; старый refresh попадает в blacklist.
Пагинация: 10 на странице, `?page_size=` до 100.

## Эндпоинты `/api/v1/`

Полное описание (параметры, примеры, ошибки) — в [Swagger UI](https://3-77-211-172.sslip.io/api/docs/).

| Метод | URL | Кто | Описание |
|---|---|---|---|
| POST | `auth/register/` | все | регистрация (`re_password`, `roles`: по умолчанию `["tenant"]`) → 201 |
| POST | `auth/login/` | все | `access`, `refresh`, `user`; роли (`roles`) в payload токена |
| POST | `auth/refresh/` | все | новый access + новый refresh |
| POST | `auth/logout/` | авторизованный | refresh в blacklist → 204 |
| GET | `auth/me/` | авторизованный | текущий пользователь (`roles`) |
| POST | `auth/me/roles/` | авторизованный | добавить себе роль `{"role": "landlord"}`, идемпотентно → 200 |
| GET | `listings/` | все | активные объявления; фильтры ниже |
| POST | `listings/` | `add_listing` | создание, владелец берётся из токена |
| GET | `listings/<id>/` | все | карточка (неактивные видит только владелец); просмотр записывается |
| PUT/PATCH/DELETE | `listings/<id>/` | владелец + `change_` / `delete_listing` | удалить можно только объявление без броней, иначе 409 с советом скрыть его через `toggle-status` |
| PATCH | `listings/<id>/toggle-status/` | владелец + `change_listing` | переключить или `{"is_active": false}` |
| GET | `listings/my/` | `add_listing` | свои объявления, включая неактивные |
| GET | `listings/popular/` | все | по числу просмотров |
| GET | `listings/searches/popular/` | все | популярные запросы, `?limit=` (1–100) |
| GET | `listings/searches/my/` | авторизованный | своя история поиска |
| GET / POST | `listings/<id>/reviews/` | GET все, POST `add_review` | отзыв только после завершённого проживания; повторный отзыв → 409 `You have already reviewed your stays at this listing.` |
| GET / POST | `bookings/` | `add_booking` | свои брони (`?state=active\|completed\|cancelled\|rejected`) / создать |
| GET | `bookings/<id>/` | арендатор или владелец жилья | |
| PATCH | `bookings/<id>/cancel/` | `add_booking`, своя бронь | pending/confirmed, не позже `start − N дней` |
| GET | `bookings/requests/` | `change_booking` | заявки на свои объявления, `?status=` |
| PATCH | `bookings/<id>/confirm/` | `change_booking`, владелец жилья | только pending и не просроченная |
| PATCH | `bookings/<id>/reject/` | `change_booking`, владелец жилья | только pending |

Фильтры `GET listings/`: `search` (все слова в заголовке или описании), `price_min`, `price_max`,
`city`, `district` (без учёта регистра, точное совпадение), `rooms_min`, `rooms_max`,
`housing_type` (через запятую: `apartment,house`), `ordering`: `price`, `created_at`, `views`,
`reviews`, `rating` (с `-` по убыванию; объявления без оценок всегда в конце).
Неверный параметр → 400 с описанием.

## Правила бронирования

- Даты не в прошлом, выезд позже заезда, не более 365 ночей, нельзя бронировать своё и скрытое объявление.
- Периоды пересекаются, если `start1 < end2` и `end1 > start2`. День выезда одной брони и заезда
  другой могут совпадать.
- Новую бронь нельзя создать на даты, занятые подтверждённой (409), и на даты, пересекающиеся с
  собственной заявкой арендатора (409).
- `price_per_night` фиксируется при создании; `total_price` = `price_per_night` × ночи, вычисляется и в БД не хранится.
- При подтверждении (`confirm`) в транзакции берётся блокировка строки объявления
  (`select_for_update`): два одновременных подтверждения пересекающихся заявок не могут оба
  пройти. Конфликт с подтверждённой бронью → 409, остальные пересекающиеся pending
  автоматически переводятся в rejected.
- Срок отмены: не позже `start_date − BOOKING_CANCELLATION_DEADLINE_DAYS` дней (из `.env`, по умолчанию 1).
- Коды ответов: некорректные данные → 400; данные верны, но состояние не позволяет действие → 409.

Переходы статусов (`ALLOWED_TRANSITIONS` в `bookings/models.py`):

| Из статуса | Можно перейти в |
|---|---|
| `pending` | `confirmed`, `rejected`, `cancelled` |
| `confirmed` | `cancelled` |
| `rejected` | — |
| `cancelled` | — |

**Просроченная заявка**: `pending`, у которой день заезда уже наступил. Подтвердить её нельзя
(409 `Booking request has expired.`), в `?state=active` она не попадает. Статус в БД не меняется
(фоновых задач нет): правило применяется при чтении и при действиях.

Где живут правила: `bookings/models.py` (`clean()`, переходы, `is_expired`) → `bookings/services.py`
(действия в транзакции с блокировками: создать, подтвердить, отклонить, отменить) →
`bookings/views.py` (разбор запроса и права). Сериализатор и views правил не дублируют.
Админка броней и отзывов **только для чтения**: статус меняется через API и сервис, чтобы админка не обходила правила.

## Пользователи

Пользователей деактивируют, а не удаляют: в админке удаление отключено, есть действия
«Деактивировать» и «Активировать» (`users/services.py`). Деактивация ставит `is_active=False` и заносит
все refresh-токены пользователя в blacklist, поэтому доступ пропадает сразу; вход невозможен.
Объявления, брони и отзывы остаются.

## Запуск локально (Windows, без Docker)

Нужны Python 3.14 и MySQL 8.4 (Django 6.1 не работает с MySQL 8.0).

```powershell
py -3.14 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        # затем впишите свои значения
```

Создайте базу и пользователя (под root):

```sql
CREATE DATABASE rental_housing CHARACTER SET utf8mb4;
CREATE USER 'rental_user'@'localhost' IDENTIFIED BY '<пароль из .env>';
GRANT ALL PRIVILEGES ON rental_housing.* TO 'rental_user'@'localhost';
GRANT ALL PRIVILEGES ON `test\_rental_housing`.* TO 'rental_user'@'localhost';  -- для тестов
```

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Для быстрой проверки без MySQL поставьте в `.env` `MYSQL=False` (будет SQLite).

> Если `django-admin.exe` блокируется политикой Windows, используйте `python -m django ...`.

## Развёртывание на AWS (EC2 + RDS)

Production-стек (Nginx + HTTPS Let's Encrypt → Gunicorn → Amazon RDS MySQL): `docker-compose.ec2.yml`,
скрипты в `deploy/`, подробная инструкция на немецком: [docs/DEPLOYMENT.de.md](docs/DEPLOYMENT.de.md).
Локальный запуск ниже не меняется; `USE_HTTPS` включается только на сервере.

## Запуск в Docker

```bash
cp .env.example .env     # заполните значения (см. ниже)
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

API: `http://localhost:${WEB_PORT:-8000}/api/v1/`, админка: `/admin/`.

Что делает compose:
- `db` (mysql:8.4) с healthcheck; данные лежат в папке `mysql_data/` рядом с compose-файлом (bind mount, в git не попадает). **Порт опубликован только на localhost**:
  приложение обращается к базе по внутреннему имени `db`, а для IDE база доступна на
  `127.0.0.1:3366` (пользователь и пароль из `.env`). Из сети и интернета она недоступна; на сервере
  строку `ports` у `db` можно убрать.
- `web` стартует, только когда `db` прошла healthcheck. Команда запуска: `migrate` →
  `collectstatic` → `gunicorn`. Процесс идёт под непривилегированным пользователем.
- `MYSQL_HOST` внутри контейнера принудительно `db` (в `.env` может стоять `127.0.0.1` для локальной разработки).

Переменные `.env`:

| Переменная | Значение |
|---|---|
| `SECRET_KEY` | в **одинарных кавычках** (в ключе бывает `$`, иначе compose его исказит) |
| `DEBUG` | `False` на сервере |
| `ALLOWED_HOSTS` | через запятую: IP или домен сервера |
| `CSRF_TRUSTED_ORIGINS` | через запятую, со схемой: `http://203.0.113.10` |
| `MYSQL`, `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_HOST`, `MYSQL_PORT` | подключение к базе |
| `MYSQL_ROOT_PASSWORD` | root-пароль контейнера MySQL (только для Docker) |
| `BOOKING_CANCELLATION_DEADLINE_DAYS` | срок отмены брони, дней до заезда |
| `WEB_PORT` | порт приложения на хосте (по умолчанию 8000) |

Полезные команды: `docker compose logs -f web`, `docker compose down` (данные сохранятся в `mysql_data/`).
Для полного сброса БД остановите контейнеры (`docker compose down`) и удалите папку `mysql_data/`.

## Демонстрационные данные

Команда `seed_demo` создаёт вымышленные данные: 35 пользователей (10 арендодателей, 20 арендаторов, 5 с обеими ролями), 50 объявлений в 12 городах Германии, 186 броней во всех состояниях, 54 отзыва, 457 просмотров и 134 поисковых запроса. Даты считаются от дня запуска.

```powershell
# первый запуск: пароли трёх демо-аккаунтов (landlord01, tenant01, both01) пишутся в файл ВНЕ репозитория
python manage.py seed_demo --credentials-file C:\path\outsideepo\demo-creds.json
python manage.py seed_demo --credentials-file ...   # повтор безопасен: дубликатов не будет
python manage.py seed_demo --refresh --yes --credentials-file ...   # удалить демо-данные и создать заново
python manage.py seed_demo --purge --yes            # удалить только демо-данные
```

Демо-пользователи имеют e-mail `@demo.rental-housing.test`; `--purge` не трогает остальных пользователей, администраторов и чужие брони. Пароли нигде не печатаются.

## Postman

Коллекция `postman/rental-housing.postman_collection.json` (155 запросов, 399 проверок: позитивные и негативные сценарии всех эндпоинтов) и окружения `rental-housing.local` / `rental-housing.aws` (`base_url`). Токены и ID сохраняются автоматически, пароль теста генерируется при каждом запуске. Папки A-E создают тестовые данные: запускайте их только на локальной базе. Папка F использует демо-аккаунты (задайте `demo_*` переменные у себя). Запуск без интерфейса: `npx newman run postman/rental-housing.postman_collection.json -e postman/rental-housing.local.postman_environment.json`.

## Тесты

```powershell
python manage.py test
```

**267 автоматических тестов**: `APITestCase` в `tests.py` каждого приложения (216), 25 тестов документации в `apps/core/test_openapi.py` и 26 тестов демо-данных в `apps/core/test_seed_demo.py`. Документация: схема без ошибок и предупреждений, все эндпоинты описаны, теги, JWT, фильтры, английский язык, Swagger/ReDoc, редирект с `/`, рабочие примеры. Авторизация настоящим токеном
`AccessToken.for_user(user)` в заголовке, не `force_authenticate`: middleware проверяет заголовок
раньше DRF. Тесты идут на отдельную базу `test_rental_housing`. Есть тест реальной гонки на потоках
(одновременное подтверждение пересекающихся броней): ему нужен настоящий MySQL (блокировки строк), на SQLite он не проходит.

## Деплой на AWS EC2 (Ubuntu)

1. **Security Group**: входящие правила — SSH `22` только с вашего IP, HTTP `80` с `0.0.0.0/0`.
   Порты `3306` и `8000` **не открывайте**.
2. **Инстанс**: Ubuntu 24.04 LTS, тип от `t3.small` (для MySQL 8.4 и gunicorn `t3.micro` на пределе по памяти),
   диск от 20 ГБ, свой key pair (`.pem`).
3. **Elastic IP**: выделите и привяжите к инстансу, иначе публичный IP меняется при остановке.
4. Подключение и установка Docker:
   ```bash
   ssh -i key.pem ubuntu@<ELASTIC_IP>
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker ubuntu && exit        # переподключитесь, чтобы группа применилась
   ```
5. Код и настройки:
   ```bash
   git clone <URL вашего репозитория> app && cd app
   cp .env.example .env && nano .env
   ```
   В `.env` задайте: `DEBUG=False`, свежий `SECRET_KEY` в одинарных кавычках, сложные
   `MYSQL_PASSWORD` и `MYSQL_ROOT_PASSWORD`, `ALLOWED_HOSTS=<ELASTIC_IP>`,
   `CSRF_TRUSTED_ORIGINS=http://<ELASTIC_IP>`, **`WEB_PORT=80`**.
6. Запуск:
   ```bash
   docker compose up -d --build
   docker compose exec web python manage.py createsuperuser
   ```
7. Проверка: `http://<ELASTIC_IP>/api/v1/listings/` должен вернуть JSON, `/admin/` — страницу входа.

Обновление версии: `git pull && docker compose up -d --build`.

## Типичные проблемы

| Симптом | Причина и решение |
|---|---|
| `Access denied` от web при втором запуске после смены `MYSQL_PASSWORD` | образ mysql применяет пароль только при первом создании БД. Верните старый пароль либо остановите контейнеры и удалите папку `mysql_data/` (данные пропадут) |
| `DisallowedHost` / 400 на сервере | IP или домен не указан в `ALLOWED_HOSTS` |
| 403 CSRF в админке | не указан `CSRF_TRUSTED_ORIGINS` (со схемой `http://`) |
| compose пишет `variable is not set` | в значении `.env` есть `$`; возьмите значение в одинарные кавычки |
| порт уже занят | поменяйте `WEB_PORT` в `.env` |

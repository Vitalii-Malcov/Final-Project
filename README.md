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
deploy/                 скрипты и конфигурация production (AWS EC2): deploy.sh, push.sh, rollback.sh, nginx, IAM-шаблоны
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
просмотры не записываются; запрос HEAD просмотром не считается (пишется только GET).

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
| GET | `listings/<id>/` | все | карточка (неактивные и объявления деактивированных владельцев видит только владелец, остальным 404); просмотр записывается только при GET (не HEAD) |
| PUT/PATCH/DELETE | `listings/<id>/` | владелец + `change_` / `delete_listing` | удалить можно только объявление без броней, иначе 409 с советом скрыть его через `toggle-status` |
| PATCH | `listings/<id>/toggle-status/` | владелец + `change_listing` | переключить или `{"is_active": false}`; при скрытии pending-заявки объявления отклоняются |
| GET | `listings/my/` | `add_listing` | свои объявления, включая неактивные |
| GET | `listings/popular/` | все | по числу просмотров |
| GET | `listings/searches/popular/` | все | популярные запросы, `?limit=` (1–100) |
| GET | `listings/searches/my/` | авторизованный | своя история поиска: ключевое слово и использованные фильтры |
| GET / POST | `listings/<id>/reviews/` | GET все, POST `add_review` | отзыв только после завершённого проживания и не позже `REVIEW_PERIOD_DAYS` дней после выезда (иначе 409 `The review period for your stays at this listing has ended.`); повторный отзыв → 409 `You have already reviewed your stays at this listing.` |
| GET / POST | `bookings/` | `add_booking` | свои брони (`?state=active\|completed\|cancelled\|rejected`) / создать |
| GET | `bookings/<id>/` | арендатор или владелец жилья | |
| PATCH | `bookings/<id>/cancel/` | арендатор своей брони (`add_booking`) или владелец жилья (`change_booking`) | см. таблицу «Кто и когда может отменить бронь»; ответ содержит `cancelled_by` |
| GET | `bookings/requests/` | `change_booking` | заявки на свои объявления, `?status=` |
| PATCH | `bookings/<id>/confirm/` | `change_booking`, владелец жилья | только pending и не просроченная |
| PATCH | `bookings/<id>/reject/` | `change_booking`, владелец жилья | только pending (просроченную тоже можно отклонить) |

Фильтры `GET listings/`: `search` (все слова в заголовке или описании), `price_min`, `price_max`,
`city`, `district` (без учёта регистра, точное совпадение), `rooms_min`, `rooms_max`,
`housing_type` (через запятую: `apartment,house`), `ordering`: `price`, `created_at`, `views`,
`reviews`, `rating` (с `-` по убыванию; объявления без оценок всегда в конце).
Неверный параметр → 400 с описанием.

## Правила бронирования

- Даты не в прошлом, заезд не позже чем через `BOOKING_MAX_ADVANCE_DAYS` дней (по умолчанию 365; иначе 400 `Check-in date cannot be more than N days ahead.`), выезд позже заезда, не более 365 ночей, нельзя бронировать своё, скрытое объявление и объявление деактивированного арендодателя (400 `Listing not found or not available for booking.`).
- Периоды пересекаются, если `start1 < end2` и `end1 > start2`. День выезда одной брони и заезда
  другой могут совпадать.
- Новую бронь нельзя создать на даты, занятые подтверждённой (409), и на даты, пересекающиеся с
  собственной заявкой арендатора (409).
- `price_per_night` фиксируется при создании (максимум 99 999 999.99); `total_price` = `price_per_night` × ночи, вычисляется и в БД не хранится. Максимум при 365 ночах: 36 499 999 996.35 (в схеме API `max_digits=14`).
- При подтверждении (`confirm`) в транзакции берётся блокировка строки объявления
  (`select_for_update`): два одновременных подтверждения пересекающихся заявок не могут оба
  пройти. Конфликт с подтверждённой бронью → 409, остальные пересекающиеся pending
  автоматически переводятся в rejected.
- Срок отмены `BOOKING_CANCELLATION_DEADLINE_DAYS` (из `.env`, по умолчанию 1; отрицательное значение — ошибка конфигурации при старте) действует **только для подтверждённой** брони: её можно отменить не позже `start_date − N` дней. Заявку `pending` арендатор вправе отозвать в любой момент, в том числе просроченную: даты она не занимает.
- Срок отзыва `REVIEW_PERIOD_DAYS` (по умолчанию 30): отзыв можно оставить, пока с даты выезда прошло не больше N дней (день N включительно). Есть завершённые проживания, но у всех срок вышел → 409 `The review period for your stays at this listing has ended.`; завершённых проживаний нет вовсе → 403.
- Переменные `BOOKING_CANCELLATION_DEADLINE_DAYS` (≥ 0), `BOOKING_MAX_ADVANCE_DAYS` (≥ 1) и `REVIEW_PERIOD_DAYS` (≥ 1) проверяются при старте: неверное значение — `ImproperlyConfigured`.
- Коды ответов: некорректные данные → 400; данные верны, но состояние не позволяет действие → 409.

Переходы статусов (`ALLOWED_TRANSITIONS` в `bookings/models.py`):

| Из статуса | Можно перейти в |
|---|---|
| `pending` | `confirmed`, `rejected`, `cancelled` |
| `confirmed` | `cancelled` (арендатор до срока отмены, владелец жилья до заезда) |
| `rejected` | — |
| `cancelled` | — |

### Кто и когда может отменить бронь (`PATCH bookings/<id>/cancel/`)

Бронь находит тот, кто её арендатор или владелец объявления; для чужой брони ответ 404. Кто отменил, сохраняется в `cancelled_by` (`tenant` / `landlord`) и возвращается в ответе.

| Статус брони | Арендатор | Владелец жилья |
|---|---|---|
| `pending` | в любой момент, в том числе просроченную | нельзя: 409 `Use reject for pending requests.` (используйте `reject`) |
| `confirmed` | не позже `start_date − BOOKING_CANCELLATION_DEADLINE_DAYS` дней, позже 409 | пока `start_date` позже сегодняшнего дня; со дня заезда 409 (срок отмены арендатора на владельца не действует) |
| `rejected`, `cancelled` | 409 | 409 |

### Скрытие объявления и деактивация владельца

- Скрытие объявления (`toggle-status`) в той же транзакции отклоняет все его `pending`-заявки (`rejected`). Деактивация владельца (`users/services.deactivate_user`) делает то же для заявок на все его объявления.
- **Подтверждённые брони не трогаются**: это обязательство перед арендатором. Владелец может отменить такую бронь явно через `cancel` (до заезда).
- `confirm` для заявки на скрытое объявление (или объявление деактивированного владельца) → 409 `Listing is not available for booking.`

**Просроченная заявка**: `pending`, у которой день заезда уже наступил. Подтвердить её нельзя
(409 `Booking request has expired.`), в `?state=active` она не попадает. Арендатор может её отозвать (`cancel`), арендодатель — отклонить (`reject`). Статус в БД не меняется
(фоновых задач нет): правило применяется при чтении и при действиях.

Где живут правила: `bookings/models.py` (`clean()`, переходы, `is_expired`) → `bookings/services.py`
(действия в транзакции с блокировками: создать, подтвердить, отклонить, отменить) →
`bookings/views.py` (разбор запроса и права). Сериализатор и views правил не дублируют.
Админка броней и отзывов **только для чтения**: статус меняется через API и сервис, чтобы админка не обходила правила.

## Пользователи

Пользователей деактивируют, а не удаляют: в админке удаление отключено, есть действия
«Деактивировать» и «Активировать» (`users/services.py`). Деактивация ставит `is_active=False` и заносит
все refresh-токены пользователя в blacklist, поэтому доступ пропадает сразу; вход невозможен.
Объявления, брони и отзывы остаются; pending-заявки на его объявления отклоняются, подтверждённые брони остаются.

- В форме пользователя в админке поле `is_active` **только для чтения**: статус меняют действия «Деактивировать» / «Активировать», иначе галочка обходила бы отзыв refresh-токенов.
- Деактивированный пользователь не может войти и обновить токен; его access-токен не принимается, пока он неактивен. Ограничение JWT: access-токен не отзывается, поэтому после повторной активации тот же токен снова действителен до конца срока жизни (30 минут); отозванные refresh-токены не восстанавливаются.
- Объявления деактивированного арендодателя скрыты из публичной выдачи (список, поиск, популярные, карточка, отзывы → 404), на них нельзя создать бронь. `Listing.is_active` при этом не меняется (`owner__is_active=True` в `ListingQuerySet.active()`): после повторной активации ранее активные объявления снова видны, скрытые владельцем остаются скрытыми; брони и отзывы сохраняются.
- Email хранится в нижнем регистре при любом способе создания (API, `UserManager`, админка: `User.clean()`/`save()`). Одновременная регистрация с одним email даёт один аккаунт и один 400 (`A user with this email already exists.`), а не 500.
- Удаление объявления (`DELETE listings/<id>/`) выполняется под блокировкой строки объявления (`select_for_update`): гонка с созданием брони даёт 409 или 400, а не потерю данных.

## История поиска

`GET listings/` на первой странице (`page` не задан или `1`) записывает поиск, если задан хотя бы один критерий: `search`, `city`, `district`, `price_min`, `price_max`, `rooms_min`, `rooms_max`, `housing_type`. `ordering` и `page` критериями не считаются, листание (`page > 1`) не пишется. Сохраняются ключевое слово и фильтры (`null` — фильтр не использовался); `keyword`, `city`, `district` нормализуются (нижний регистр, один пробел), `housing_type` хранится как список через запятую. Поиск только по фильтрам имеет пустой `keyword`. `searches/my/` отдаёт все эти поля; `searches/popular/` считает только записи с непустым `keyword`.

## Лимиты запросов (429)

Ограничены только эндпоинты авторизации; остальной API без лимитов. При превышении ответ `429` с заголовком `Retry-After` (секунды до следующей попытки).

| Эндпоинт | Ключ лимита | По умолчанию | Переменная |
|---|---|---|---|
| `auth/login/` | email из тела запроса (без регистра) | 10 в минуту | `THROTTLE_LOGIN_EMAIL` |
| `auth/login/` | IP клиента | 30 в минуту | `THROTTLE_LOGIN_IP` |
| `auth/register/` | IP клиента | 20 в час | `THROTTLE_REGISTER` |
| `auth/refresh/` | IP клиента | 30 в минуту | `THROTTLE_REFRESH` |

Формат значения: `число/период` (`sec`, `min`, `hour`, `day`). Счётчики хранятся в локальном кэше процесса (`LocMemCache`): у каждого воркера Gunicorn свой счётчик, поэтому фактический лимит до `лимит × число воркеров`. На сервере дополнительно действует `limit_req` Nginx (`deploy/nginx/default.conf.template`). За Nginx (`USE_HTTPS=True`) Django берёт IP из `X-Forwarded-For` (`NUM_PROXIES=1`); Nginx перезаписывает этот заголовок значением `$remote_addr`, поэтому клиент не может подделать IP. Лимит по email срабатывает и при правильном пароле. Перед каждым тестом кэш очищается.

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

Публичный адрес: https://3-77-211-172.sslip.io. Подробная инструкция на немецком: [docs/DEPLOYMENT.de.md](docs/DEPLOYMENT.de.md),
runbook (туннель, остановка, удаление, аудит IAM): [deploy/aws/RUNBOOK.md](deploy/aws/RUNBOOK.md).

```
Internet -- HTTPS --> Nginx --> Gunicorn --> Django --TLS (VERIFY_IDENTITY)--> Amazon RDS MySQL 8.4 (приватная)
```

| Компонент | Значение |
|---|---|
| Сервер | AWS EC2 `t3.micro`, Ubuntu 24.04, x86_64, диск gp3 16 ГБ, CPU Credits Standard, swap 2 ГБ, Frankfurt `eu-central-1`, Elastic IP |
| База | Amazon RDS MySQL 8.4, **приватная** (`PubliclyAccessible=false`), порт 3306 открыт только Security Group сервера, TLS `VERIFY_IDENTITY` |
| Веб | Nginx (TLS Let's Encrypt, Rate Limiting, Docker DNS) → Gunicorn (2 воркера) |
| Образы | зафиксированы: Python 3.14.10, MySQL 8.4.13 (локально), Nginx 1.27.5, Certbot 5.10.0 |

Production-стек: `docker-compose.ec2.yml`, скрипты в `deploy/`. Локальная разработка ниже не меняется; `USE_HTTPS` включается только на сервере.

**Первичная установка** (один раз, на новом сервере; кода через git на сервере нет):

1. Передать код архивом: `git archive HEAD | ssh ... 'tar -xf - -C ~/Final-Project'`.
2. `bash deploy/ec2-setup.sh`: Docker, swap, cron для перезагрузки Nginx после обновления сертификата.
3. `bash deploy/make-env.sh`: создаёт `.env.production` (права 600; секреты не показываются).
4. `bash deploy/init-https.sh`: первый сертификат Let's Encrypt и запуск стека. **На работающем сервере не запускать повторно.**

**Обновление** (на сервере нет git, версия = commit SHA): с ПК `DEPLOY_HOST=ubuntu@<ip> bash deploy/push.sh`.
Скрипт загружает `git archive HEAD` на сервер, собирает новый образ рядом с работающим, проверяет его (`check --deploy`,
`makemigrations --check`, валидация OpenAPI, `nginx -t`, наличие новых миграций), сохраняет точку отката, переключает версию,
ждёт `healthy`, проверяет HTTP и HTTPS и при сбое откатывается автоматически.

**Healthcheck**: контейнер `web` проверяет `GET /api/v1/listings/` (без поиска: ничего не пишет в БД, JWT не нужен), читая из RDS.

**Rollback**: `bash deploy/rollback.sh` на сервере. Точку отката (код без `.env*`/`certs`/ключей и образ `:rollback`) создаёт `deploy.sh` перед каждым обновлением.
**Откат образа не откатывает MySQL.** Если в версии есть новые миграции, `deploy.sh` останавливается до изменений и требует
снимок RDS и флаг `--allow-migrations`; после него автоматический откат отключён. Восстановление RDS и обратные миграции production автоматически не выполняются.

**Rate Limiting (Nginx, HTTP 429)**: login и admin login 5/мин (burst 5), register 10/мин (burst 10), refresh 30/мин (burst 10), остальное 20/с (burst 40).

**Резервные копии и остановка**: перед любыми изменениями снимок RDS (`aws rds create-db-snapshot`); безопасная последовательность остановки
и удаления (в том числе: остановленная RDS **автоматически запускается через 7 дней**, хранилище и снимки расходуют кредиты) описана в
[deploy/aws/RUNBOOK.md](deploy/aws/RUNBOOK.md). Изменения инфраструктуры согласуются отдельно; IAM-шаблоны (`deploy/aws/iam-policy*.json`) ничего не применяют сами.

**`docker-compose.aws.yaml`** не является production-конфигурацией: он запускает локальный Django против RDS через SSH-туннель
(значения из `.env.aws`, TLS не отключается; см. раздел 1 runbook).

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

Переменные окружения (`.env` локально, `.env.production` на сервере; примеры значений: `.env.example`):

| Переменная | Назначение, допустимые значения | По умолчанию | Где | Обязательна |
|---|---|---|---|---|
| `SECRET_KEY` | ключ Django, в **одинарных кавычках** (в ключе бывает `$`); на сервере не короче 50 символов | нет | везде | да |
| `DEBUG` | `True` / `False`; на сервере только `False` | `False` | везде | нет |
| `ALLOWED_HOSTS` | через запятую: домен или IP; на сервере без `*` | пусто | везде | на сервере да |
| `CSRF_TRUSTED_ORIGINS` | через запятую, со схемой: локально `http://localhost:8000`, на сервере `https://3-77-211-172.sslip.io` | пусто | сервер/админка | на сервере да |
| `MYSQL` | `True` — MySQL, `False` — SQLite (для быстрых проверок) | `False` | везде | нет |
| `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_HOST`, `MYSQL_PORT` | подключение к базе (на сервере: endpoint RDS) | см. `settings.py` | везде | при `MYSQL=True` |
| `MYSQL_ROOT_PASSWORD` | root-пароль контейнера MySQL | нет | только локальный Docker | для `docker-compose.yml` |
| `MYSQL_SSL` | `True` — TLS к MySQL с проверкой сертификата (RDS) | `False` | production / туннель | на сервере да |
| `MYSQL_SSL_CA` | путь к CA RDS внутри контейнера, `/run/certs/rds-ca.pem` | нет | production / туннель | при `MYSQL_SSL=True` |
| `USE_HTTPS` | `True` — Secure cookies, HSTS, редирект на HTTPS (с `DEBUG=True` сервер не стартует) | `False` | только сервер | на сервере да |
| `SECURE_HSTS_SECONDS` | срок HSTS в секундах; `31536000` (год) после проверки | `86400` | только сервер при `USE_HTTPS=True` | нет |
| `GUNICORN_WORKERS` | число воркеров Gunicorn (целое) | `2` | только сервер | нет |
| `DOMAIN` | домен для Nginx и сертификата, например `3-77-211-172.sslip.io` | нет | только сервер | на сервере да |
| `LETSENCRYPT_EMAIL` | e-mail для Let's Encrypt; пусто = регистрация без контакта | пусто | только сервер | нет |
| `BOOKING_CANCELLATION_DEADLINE_DAYS` | за сколько дней до заезда можно отменить **подтверждённую** бронь; целое `>= 0` (иначе ошибка конфигурации) | `1` | везде | нет |
| `BOOKING_MAX_ADVANCE_DAYS` | насколько далеко вперёд можно бронировать (дней до заезда); целое `>= 1` | `365` | везде | нет |
| `REVIEW_PERIOD_DAYS` | сколько дней после выезда можно оставить отзыв; целое `>= 1` | `30` | везде | нет |
| `THROTTLE_LOGIN_EMAIL`, `THROTTLE_LOGIN_IP`, `THROTTLE_REGISTER`, `THROTTLE_REFRESH` | лимиты запросов `число/период`, см. «Лимиты запросов» | `10/min`, `30/min`, `20/hour`, `30/min` | везде | нет |
| `WEB_PORT` | порт приложения на хосте | `8000` | только локальный Docker | нет |

Полезные команды: `docker compose logs -f web`, `docker compose down` (данные сохранятся в `mysql_data/`).
Для полного сброса БД остановите контейнеры (`docker compose down`) и удалите папку `mysql_data/`.

## Демонстрационные данные

Команда `seed_demo` создаёт вымышленные данные: 35 пользователей (10 арендодателей, 20 арендаторов, 5 с обеими ролями), 50 объявлений в 12 городах Германии, 186 броней во всех состояниях, 54 отзыва, 457 просмотров и 134 поисковых запроса. Даты считаются от дня запуска.

```powershell
# первый запуск: пароли трёх демо-аккаунтов (landlord01, tenant01, both01) пишутся в файл ВНЕ репозитория
python manage.py seed_demo --credentials-file C:\path\outside
epo\demo-creds.json
python manage.py seed_demo --credentials-file ...   # повтор безопасен: дубликатов не будет
python manage.py seed_demo --refresh --yes --credentials-file ...   # удалить демо-данные и создать заново
python manage.py seed_demo --purge --yes            # удалить только демо-данные
```

Демо-пользователи имеют e-mail `@demo.rental-housing.test`; `--purge` не трогает остальных пользователей, администраторов и чужие брони. Пароли нигде не печатаются.

## Postman

Коллекция `postman/rental-housing.postman_collection.json` (155 запросов, около 400 проверок: позитивные и негативные сценарии всех эндпоинтов) и окружения `rental-housing.local` (`http://127.0.0.1:8000/api/v1`) / `rental-housing.aws` (`https://3-77-211-172.sslip.io/api/v1`); `base_url` без завершающего слеша, пути эндпоинтов заканчиваются `/`. Токены и ID сохраняются автоматически, пароль теста генерируется при каждом запуске, настоящих паролей в файлах нет.

- **Только локально:** папки **A-E** (создают пользователей и объявления `@postman.test`, содержат удаление и конфликты).
- Папка **F** использует демо-аккаунты после `seed_demo` (задайте переменные `demo_*` у себя): её можно запускать и на AWS (до двух демо-отзывов, повтор безопасен: 409), но не на чужой базе.
- **На production полный запуск коллекции запрещён.** Там допустимы только папка F и отдельные читающие запросы (например 0.1, B11, C24, G4); нагрузочные и разрушающие сценарии не запускать.
- Запуск без интерфейса (локальная база): `npx newman run postman/rental-housing.postman_collection.json -e postman/rental-housing.local.postman_environment.json`.

## Тесты

```powershell
python manage.py test
```

**299 автоматических тестов**: `APITestCase` в `tests.py` каждого приложения (221), 25 тестов документации в `apps/core/test_openapi.py`, 26 тестов демо-данных в `apps/core/test_seed_demo.py` и 27 regression-тестов по итогам независимого Code Review в `apps/core/test_review_fixes.py` (видимость объявлений деактивированного владельца, деактивация и токены, нормализация email, HEAD, настройки, гонки при регистрации и удалении объявления). Документация: схема без ошибок и предупреждений, все эндпоинты описаны, теги, JWT, фильтры, английский язык, Swagger/ReDoc, редирект с `/`, рабочие примеры. Авторизация настоящим токеном
`AccessToken.for_user(user)` в заголовке, не `force_authenticate`: middleware проверяет заголовок
раньше DRF. Тесты идут на отдельную базу `test_rental_housing`. Есть тесты реальных гонок на потоках
(подтверждение пересекающихся броней, регистрация с одним email, удаление объявления против создания брони): им нужен настоящий MySQL (блокировки строк), на SQLite они не проходят. Тесты никогда не запускайте против AWS RDS.

## Типичные проблемы

| Симптом | Причина и решение |
|---|---|
| `Access denied` от web при втором запуске после смены `MYSQL_PASSWORD` | образ mysql применяет пароль только при первом создании БД. Верните старый пароль либо остановите контейнеры и удалите папку `mysql_data/` (данные пропадут) |
| `DisallowedHost` / 400 на сервере | IP или домен не указан в `ALLOWED_HOSTS` |
| 403 CSRF в админке | не указан `CSRF_TRUSTED_ORIGINS` (со схемой `http://`) |
| compose пишет `variable is not set` | в значении `.env` есть `$`; возьмите значение в одинарные кавычки |
| порт уже занят | поменяйте `WEB_PORT` в `.env` |

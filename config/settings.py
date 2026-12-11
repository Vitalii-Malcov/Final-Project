from datetime import timedelta
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# django-environ reads variables from .env and converts the types (bool, list, int).
# Secrets and passwords live only in .env, only .env.example goes to git.
env = environ.Env()
environ.Env.read_env(BASE_DIR / '.env')

SECRET_KEY = env('SECRET_KEY')
DEBUG = env.bool('DEBUG', default=False)  # safe default: forgotten on the server -> off
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=[])
# For Django 4+ with HTTPS/domains a list of trusted origins is needed (used on AWS).
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=[])

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Third-party
    'rest_framework',
    'drf_spectacular',          # OpenAPI schema and Swagger UI / ReDoc
    'drf_spectacular_sidecar',  # serve Swagger UI / ReDoc locally (no CDN, works behind HTTPS)
    'rest_framework_simplejwt.token_blacklist',  # tables for the refresh token blacklist (logout)
    # Our apps (full path, because they live in the apps/ package)
    'apps.core',
    'apps.users',
    'apps.listings',
    'apps.bookings',
    'apps.reviews',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # WhiteNoise serves static files (admin) from gunicorn without nginx; it must come right after Security.
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Our JWT guard comes last: by this time the other middleware has already run.
    'apps.core.middleware.JWTProtectedRoutesMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# --- Database -------------------------------------------------------------
# MYSQL=True -> main MySQL (a requirement of the assignment), False -> SQLite for quick checks.
if env.bool('MYSQL', default=True):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': env('MYSQL_DATABASE'),
            'USER': env('MYSQL_USER'),
            'PASSWORD': env('MYSQL_PASSWORD'),
            'HOST': env('MYSQL_HOST', default='127.0.0.1'),
            'PORT': env('MYSQL_PORT', default='3306'),
            'OPTIONS': {
                'charset': 'utf8mb4',  # full UTF-8 (Cyrillic, emoji in reviews)
                # Add strict mode to the server's standard modes (ONLY_FULL_GROUP_BY,
                # NO_ZERO_DATE, etc.) instead of replacing them: an error instead of silent data truncation.
                'init_command': "SET sql_mode=CONCAT_WS(',', @@sql_mode, 'STRICT_TRANS_TABLES')",
            },
        }
    }
    # SSL/TLS connection to AWS RDS
    if env.bool('MYSQL_SSL', default=False):
        DATABASES['default']['OPTIONS'].update({
            'ssl': {
                'ca': env('MYSQL_SSL_CA'),
            },
            'ssl_mode': 'VERIFY_IDENTITY',
        })
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

# Custom user model. Set it BEFORE the first migrate: it cannot be changed painlessly afterwards.
AUTH_USER_MODEL = 'users.User'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# --- Language and time ------------------------------------------------------------
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Europe/Berlin'  # listings are for Germany; "today" for bookings is computed in Berlin time
USE_I18N = True
USE_TZ = True  # the DB stores time in UTC, the API returns it with a time zone

# --- Static files -----------------------------------------------------------
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'  # collectstatic gathers the files here in Docker

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'  # for service tables (blacklist etc.)

# True only on the server behind Nginx (see the production block at the end of this file).
USE_HTTPS = env.bool('USE_HTTPS', default=False)

# --- Cache -----------------------------------------------------------------------
# Throttle counters live in the cache. Local memory is enough for this project, but every Gunicorn worker
# has its OWN cache, so the effective limit is roughly (limit x number of workers). On the server Nginx
# additionally applies limit_req in front of Gunicorn. For one shared counter switch to a shared cache.
CACHES = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
}

# --- DRF and JWT ---------------------------------------------------------------
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ],
    # By default everything is closed; public endpoints are opened explicitly through AllowAny.
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'apps.core.pagination.DefaultPagination',
    # JSON only: the DRF browsable interface is not needed, we test through Postman.
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
    # Schema generator for the API documentation (drf-spectacular).
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    # Rate limits only for the auth endpoints (the rest of the API is not throttled). The scopes are used by
    # apps/users/throttling.py and the views; a rate is "number/period" (second, minute, hour, day).
    'DEFAULT_THROTTLE_RATES': {
        'login_email': env('THROTTLE_LOGIN_EMAIL', default='10/min'),  # per email address, any IP
        'login_ip': env('THROTTLE_LOGIN_IP', default='30/min'),        # per client IP, any email
        'register': env('THROTTLE_REGISTER', default='20/hour'),
        'refresh': env('THROTTLE_REFRESH', default='30/min'),
    },
    # Without this every client on the server would look like ONE IP, the address of Nginx, and share a limit.
    # With 1 proxy DRF takes the client IP from the LAST entry of X-Forwarded-For; Nginx overwrites that header
    # with $remote_addr (deploy/nginx/proxy_params_app), so a client cannot fake its IP.
    # Without a proxy (local runs) it is 0: the header is ignored and REMOTE_ADDR is used. NOT None: with None
    # DRF would trust the whole client-supplied X-Forwarded-For and anyone could dodge the limits by changing it.
    'NUM_PROXIES': 1 if USE_HTTPS else 0,
}

# --- OpenAPI documentation (drf-spectacular) -----------------------------------
SPECTACULAR_SETTINGS = {
    'TITLE': 'Rental Housing API',
    'DESCRIPTION': (
        'REST API of a rental housing platform: landlords publish listings, tenants search, book and review them.\n\n'
        '## Authentication\n1. Create an account with `POST /api/v1/auth/register/`.\n2. Sign in with `POST /api/v1/auth/login/` and copy the `access` token.\n3. Click **Authorize** and paste the token. It is sent as `Authorization: Bearer <token>`.\n\n'
        'Public endpoints (listing search, popular listings, reviews, popular search keywords) work without a token. Every request that changes data requires one.\n\n'
        '## Roles\nA user can be a **tenant** (books and reviews), a **landlord** (publishes listings and handles booking requests), or both. Roles are chosen at sign-up and can be extended with `POST /api/v1/auth/me/roles/`.\n\n'
        '## Pagination\nList endpoints are paginated with `?page=` and `?page_size=` (default 10, maximum 100) and return `count`, `next`, `previous` and `results`.\n\n'
        '## Errors\nErrors are JSON. Validation errors (400) map field names to lists of messages; other errors use `{"detail": "..."}`. Typical codes: 401 (no or invalid token), 403 (wrong role or not the owner), 404 (not found or hidden), 409 (conflict with the current state).'
    ),
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,           # /api/schema/ does not describe itself
    'SERVE_AUTHENTICATION': [],              # the documentation is always public, even with an expired token
    'SCHEMA_PATH_PREFIX': r'/api/v1',
    'COMPONENT_SPLIT_REQUEST': True,         # separate request/response components (read_only/write_only)
    'ENUM_GENERATE_CHOICE_DESCRIPTION': False,  # enum labels in the code are internal display names; the API uses the keys
    # Fixed names for enums that appear in several serializers (otherwise a warning about ambiguous names).
    'ENUM_NAME_OVERRIDES': {
        'RoleEnum': 'apps.users.choices.roles.Role.choices',
        'HousingTypeEnum': 'apps.listings.choices.housing_types.HousingType.choices',
        'BookingStatusEnum': 'apps.bookings.choices.statuses.BookingStatus.choices',
        'CancelledByEnum': 'apps.bookings.choices.statuses.CancelledBy.choices',
    },
    # Swagger UI and ReDoc come from drf-spectacular-sidecar (static files through WhiteNoise).
    'SWAGGER_UI_DIST': 'SIDECAR',
    'SWAGGER_UI_FAVICON_HREF': 'SIDECAR',
    'REDOC_DIST': 'SIDECAR',
    'SWAGGER_UI_SETTINGS': {
        'deepLinking': True,
        # Deliberately OFF: True would store the JWT in the browser's localStorage (it survives
        # closing the browser, any script on this domain could read it, also on shared PCs).
        'persistAuthorization': False,
        # Otherwise Swagger UI queries the external service validator.swagger.io for public addresses
        # and sends it the schema URL. None turns that off.
        'validatorUrl': None,
        'displayRequestDuration': True,
        'filter': True,
    },
    # Groups in the documentation. The names must match the TAG_* constants in apps/core/openapi.py
    # (a test checks this).
    'TAGS': [
        {'name': 'Authentication', 'description': 'Sign up, sign in, refresh the access token and sign out.'},
        {'name': 'Users', 'description': 'The current user profile and role management.'},
        {'name': 'Listings', 'description': 'Rental listings: public search and filters, '
                                             'landlord management, popular listings.'},
        {'name': 'Search', 'description': 'Search keyword history and the most popular search keywords.'},
        {'name': 'Bookings', 'description': 'Booking requests: created by tenants, '
                                             'confirmed or rejected by landlords.'},
        {'name': 'Reviews', 'description': 'Reviews of listings, written by tenants after a completed stay.'},
    ],
    'POSTPROCESSING_HOOKS': [
        'drf_spectacular.hooks.postprocess_schema_enums',
        'apps.core.openapi.english_only_descriptions',
    ],
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=30),   # short: a stolen token expires quickly
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,        # every refresh issues a new refresh token
    'BLACKLIST_AFTER_ROTATION': True,     # and the old one immediately goes to the blacklist
    'AUTH_HEADER_TYPES': ('Bearer',),
}

# Cancellation deadline: no later than N days before check-in.
BOOKING_CANCELLATION_DEADLINE_DAYS = env.int('BOOKING_CANCELLATION_DEADLINE_DAYS', default=1)
# A negative value would move the deadline to AFTER check-in: a clear configuration error at startup.
if BOOKING_CANCELLATION_DEADLINE_DAYS < 0:
    raise ImproperlyConfigured(
        f'BOOKING_CANCELLATION_DEADLINE_DAYS must be 0 or greater, got {BOOKING_CANCELLATION_DEADLINE_DAYS}.'
    )

# How far ahead a check-in date may be (days from today): bookings years ahead block the dates for no reason.
BOOKING_MAX_ADVANCE_DAYS = env.int('BOOKING_MAX_ADVANCE_DAYS', default=365)
# How long after check-out a tenant can still review the stay (days).
REVIEW_PERIOD_DAYS = env.int('REVIEW_PERIOD_DAYS', default=30)
# Wrong values fail at startup with a clear message instead of breaking bookings and reviews later.
if BOOKING_MAX_ADVANCE_DAYS < 1:
    raise ImproperlyConfigured(f'BOOKING_MAX_ADVANCE_DAYS must be 1 or greater, got {BOOKING_MAX_ADVANCE_DAYS}.')
if REVIEW_PERIOD_DAYS < 1:
    raise ImproperlyConfigured(f'REVIEW_PERIOD_DAYS must be 1 or greater, got {REVIEW_PERIOD_DAYS}.')

# --- Production: HTTPS behind Nginx (AWS EC2) --------------------------------
# Set USE_HTTPS=True only on the server. Locally the value stays False, so that
# development and tests keep working without HTTPS.
# (USE_HTTPS itself is read above, next to REST_FRAMEWORK: the throttling settings depend on it.)
if USE_HTTPS:
    # Nginx terminates TLS and reports the scheme to Gunicorn through X-Forwarded-Proto.
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = True
    # Cookies (Django admin session, CSRF) are sent only over HTTPS.
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # HSTS: 1 day by default. Raise it to 31536000 (1 year) only after a successful test.
    SECURE_HSTS_SECONDS = env.int('SECURE_HSTS_SECONDS', default=86400)
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'

    # Protection against misconfiguration: the server does not start with unsafe values.
    if DEBUG:
        raise ImproperlyConfigured('USE_HTTPS=True must not be combined with DEBUG=True.')
    if len(SECRET_KEY) < 50:
        raise ImproperlyConfigured('SECRET_KEY is too short (at least 50 characters are required).')
    if not ALLOWED_HOSTS or '*' in ALLOWED_HOSTS:
        raise ImproperlyConfigured('ALLOWED_HOSTS must contain concrete host names (no "*").')

# ---------- Stage 1: build wheels ----------
# mysqlclient is a C extension: building it needs a compiler and the MySQL client headers.
# These packages are heavy (~250 MB), so we build in a separate stage and do not take
# them into the final image: only the ready-made .whl files go there.
# The version is pinned (checked 2026-12-03): the build is reproducible and the image does not change "by itself".
FROM python:3.14.10-slim AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential pkg-config default-libmysqlclient-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
# Copy only requirements.txt first: while the dependencies are unchanged, Docker takes
# this layer from the cache, and a rebuild after a code change takes seconds, not minutes.
COPY requirements.txt .
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt


# ---------- Stage 2: final image ----------
FROM python:3.14.10-slim

# Only the RUNTIME MySQL client library (no compiler and no headers).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libmariadb3 \
    && rm -rf /var/lib/apt/lists/*

# PYTHONDONTWRITEBYTECODE: do not create .pyc files in the image.
# PYTHONUNBUFFERED: logs go straight to stdout, so `docker compose logs` can see them.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Unprivileged user: if the application is compromised, the attacker will not have
# root rights inside the container.
RUN useradd --create-home --uid 1000 app

WORKDIR /app

COPY --from=builder /wheels /wheels
COPY requirements.txt .
# --no-index: install strictly from the built wheels, without going to the internet.
RUN pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt \
    && rm -rf /wheels

COPY --chown=app:app . .

# The collectstatic directory must belong to app: otherwise the start command fails with Permission denied.
RUN mkdir -p /app/staticfiles && chown app:app /app/staticfiles

USER app

EXPOSE 8000

# Order: migrations -> static files -> server.
# `&&` stops the chain at the first error: if migrate fails, gunicorn does not start
# with an unprepared database. `exec` replaces the shell with the gunicorn process, so it receives
# stop signals (docker stop) directly and shuts down cleanly.
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py collectstatic --noinput && exec gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3"]

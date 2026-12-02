FROM ghcr.io/astral-sh/uv:python3.14-trixie-slim

WORKDIR /app 

ENV PYTHONUNBUFFERED=1
ENV UV_COMPILE_BYTECODE=1

# ensure it copies from the cache
ENV UV_LINK_MODE=copy

ENV UV_NO_DEV=1


RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-install-project

COPY . /app

RUN uv sync --frozen 

ENV PATH="/app/.venv/bin:$PATH"

# Copy every static file (the committed Tailwind CSS, images, the admin's CSS) into
# /app/staticfiles, where WhiteNoise serves them. Settings need *a* secret key just to
# load; this throwaway one is only used for this build step, never at runtime.
RUN DJANGO_DEBUG=1 DJANGO_SECRET_KEY=collectstatic-only-not-used-at-runtime \
    python manage.py collectstatic --noinput

EXPOSE 8000

ENTRYPOINT []

# gunicorn: a production web server (runserver is for development: one process, no
# hardening). 3 worker processes; 60 s before a stuck request is killed.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "60", "--access-logfile", "-"]


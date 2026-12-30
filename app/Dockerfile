FROM python:3.15-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --root-user-action=ignore -r requirements.txt
RUN useradd --system --uid 10001 studio
# The first mount of the video volume copies this owner.
RUN mkdir /videos && chown studio /videos
COPY migrations/ migrations/
COPY studio/ studio/

FROM base AS test
COPY requirements-dev.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --root-user-action=ignore -r requirements-dev.txt
COPY tests/ tests/
USER studio
CMD ["python", "-m", "pytest", "-v", "-p", "no:cacheprovider", "tests"]

FROM base AS runtime
USER studio
CMD ["python", "-m", "studio.main"]

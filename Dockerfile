# Pin the base image by digest for fully reproducible builds. Refresh deliberately:
#   docker pull python:3.12-slim && docker inspect --format='{{index .RepoDigests 0}}' python:3.12-slim
# then replace the tag below with python:3.12-slim@sha256:<digest>.
FROM python:3.12-slim

ARG TARGETOS
ARG TARGETARCH
ARG VERSION=dev
ARG VCS_REF=unknown

LABEL org.opencontainers.image.title="ParseHub API" \
      org.opencontainers.image.description="Multi-platform social media resolver API and web UI" \
      org.opencontainers.image.source="https://github.com/wuuduf/parsehub-api" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl unzip ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# JavaScript runtime for yt-dlp's YouTube n-challenge (nsig) solving via yt-dlp-ejs.
# Without a JS runtime YouTube only returns storyboard formats and every video
# fails with "Requested format is not available".
ARG DENO_VERSION=v2.9.4
RUN set -eux; \
    ARCH="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    case "${ARCH}" in \
      amd64) DENO_ARCH=x86_64-unknown-linux-gnu ;; \
      arm64) DENO_ARCH=aarch64-unknown-linux-gnu ;; \
      *) echo "unsupported arch: ${ARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /tmp/deno.zip "https://github.com/denoland/deno/releases/download/${DENO_VERSION}/deno-${DENO_ARCH}.zip"; \
    unzip -o /tmp/deno.zip -d /usr/local/bin; \
    rm /tmp/deno.zip; \
    chmod +x /usr/local/bin/deno; \
    deno --version

# Pinned uv gives us reproducible, hash-verified installs straight from uv.lock.
RUN pip install --no-cache-dir uv==0.11.29

WORKDIR /app

# Dependency layer first (no project source yet) so it caches across code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --extra api --extra object-storage

# Then the application itself, installed against the already-resolved environment.
COPY . /app
RUN uv sync --locked --no-dev --extra api --extra object-storage

RUN useradd --create-home --uid 10001 parsehub \
    && mkdir -p /data && chown parsehub:parsehub /data
USER parsehub

# Point HOME and the cache dir at the writable /data volume. Runtime libraries
# (urlextract's TLD list, yt-dlp) write to ~/.cache on import/first use; with a
# read-only root filesystem (compose.prod.yaml) writing to the image's
# /home/parsehub would crash at startup. Set after the build steps so uv's build
# cache is not redirected into an image layer.
ENV HOME=/data \
    XDG_CACHE_HOME=/data/.cache

EXPOSE 8000
ENV PARSEHUB_CONTAINER_ARCH="${TARGETOS}/${TARGETARCH}"
CMD ["uvicorn", "parsehub_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]

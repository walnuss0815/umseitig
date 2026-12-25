FROM --platform=$BUILDPLATFORM node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS web
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
WORKDIR /web
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/.npmrc ./
RUN pnpm install --frozen-lockfile --ignore-scripts
COPY frontend/ ./
RUN pnpm build

FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS py
COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_PYTHON=python3.14 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-editable --no-install-project
COPY backend/src ./src
RUN uv sync --locked --no-dev --no-editable

# Place database: a release asset of the "Places" workflow. The defaults below pin the asset the
# image ships with; CI image builds pass no build arguments and rely on them. After each places
# release, set both to the new asset URL and its sha256 (the release has a .sha256 file).
# Both empty (no release yet): /app/data stays empty and the app runs without places, lookups find
# nothing. Setting only one of the two fails the build. Override with
#   --build-arg PLACES_URL=<asset url> --build-arg PLACES_SHA256=<its sha256>
FROM --platform=$BUILDPLATFORM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS places
ARG PLACES_URL=https://github.com/walnuss0815/umseitig/releases/download/places-2026-12-25/places-2026-12-25.sqlite
ARG PLACES_SHA256=463c815908155980d7e573911baf12bb44fce96fe8f0bbe5d4955ce30a1484dd
RUN mkdir /out && python - <<'EOF'
import hashlib, os, sys, urllib.request
url, want = os.environ["PLACES_URL"], os.environ["PLACES_SHA256"]
if url or want:
    data = urllib.request.urlopen(url, timeout=120).read()
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        sys.exit(f"places sha256 {got} != {want}")
    open("/out/places.sqlite", "wb").write(data)
EOF

FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends libimage-exiftool-perl tini \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /data /import /export /app /app/models \
    && chown 1000:1000 /data /import /export
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TMPDIR=/data/tmp \
    ORT_DISABLE_TELEMETRY=1 \
    UMSEITIG_STATIC_DIR=/app/static
WORKDIR /app
# tinylens/image-orientation-small (Apache-2.0), int8; keep revision and sha256 in step with
# MODEL_URL and MODEL_SHA256 in backend/src/umseitig/ai/orientation_model.py (a test checks it)
ADD --checksum=sha256:df53b42101d5b9eaf9acbfb88b82aed9ea491118c2f81b981571f971ceb0ee3c --chmod=0444 \
    https://huggingface.co/tinylens/image-orientation-small/resolve/dfe36fa8bc66cd6242cde1fc85baba2053c60763/onnx/model_quantized.onnx \
    /app/models/orientation.onnx
COPY --from=py /app/.venv /app/.venv
COPY --from=web /web/build /app/static
COPY LICENSE NOTICE /app/
COPY --from=places /out /app/data
USER 1000:1000
VOLUME ["/data", "/import", "/export"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health/ready', timeout=4)"]
# an init as PID 1 reaps the decode children a crashed worker leaves behind
ENTRYPOINT ["tini", "--"]
CMD ["umseitig", "serve"]

# One image, two roles: `api` (default CMD) and `worker` (python -m app.worker).
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 app
WORKDIR /app
# Exact, hash-checked versions. Refresh: uv pip compile pyproject.toml --extra local-embeddings --universal \
#   --python-version 3.12 --generate-hashes -o requirements.lock
COPY requirements.lock ./
RUN pip install --no-cache-dir uv && uv pip install --system --no-cache --require-hashes -r requirements.lock
COPY backend/ backend/
COPY --from=web /web/dist web/dist
ENV FASTEMBED_CACHE_PATH=/app/models PYTHONUNBUFFERED=1
# Bake the local embedding model into the image so workers never download at runtime.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', cache_dir='/app/models')" \
 && mkdir -p /data/audio && chown -R app /data /app/models
USER app
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

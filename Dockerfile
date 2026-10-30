# syntax=docker/dockerfile:1
# AI Legislation Navigator web app: one image, codes-only graph, no model APIs.
# Build:  docker build -t ailn .
# Run:    docker run --rm -p 8000:8000 -e APP_PASSWORD=... ailn

# Slim Python runtime: FastAPI + Chainlit + rdflib + pandas. No torch and no semantic index: the
# hosted copy is codes-only and uses keyword search (labels and embeddings derive from the
# confidential taxonomy and stay local).
FROM python:3.12.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    LLM_PROVIDER=none \
    GRAPH_PATH=/app/data/graph.public.ttl.gz \
    DECISIONS_PATH=/app/data/decisions.jsonl \
    PORT=8000
WORKDIR /app
COPY requirements-app.txt .
RUN pip install -r requirements-app.txt
COPY app/ app/
COPY src/navigator/ src/navigator/
COPY config/slice.yaml config/jurisdiction_names.yaml config/router.yaml config/suggestions.yaml config/llm.yaml config/
COPY ontology/nav.ttl ontology/vocab.ttl ontology/shapes.ttl ontology/
COPY data/vocabulary.md data/graph.public.ttl.gz data/
COPY public/ public/
COPY .chainlit/config.toml .chainlit/config.toml
COPY chainlit.md .
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/health', timeout=4)"
# Render (and most hosts) set $PORT and terminate TLS in front; trust their forwarded headers.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]

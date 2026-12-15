# Kraftly API image (FastAPI + LangGraph agents + in-process MCP server).
#   docker build -t kraftly-api backend
#   docker run -p 8000:8000 --env-file backend/.env kraftly-api
# The same image runs the daily task (an Azure Container Apps Job): python -m app.tasks daily
# Settings come from environment variables (see .env.example); no secret is baked into the image.

# ---------- build: install dependencies into a virtualenv
FROM python:3.12-slim AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt
# Slim image = faster cold start (the API scales to zero, so every first visit downloads the image).
# chromadb installs these for features Kraftly never uses: its Kubernetes cluster mode and its built-in ONNX
# MiniLM embedding model (Kraftly embeds with Gemini, or local hashing in tests). Chroma itself, LangChain,
# LangGraph, MCP and everything Kraftly imports stay. ~184 MB less; tests and evals pass without them.
RUN pip uninstall -y kubernetes aiohttp-retry durationpy oauthlib requests-oauthlib websocket-client \
        onnxruntime flatbuffers tokenizers huggingface-hub hf-xet fsspec filelock

# ---------- run: slim image, non-root user
FROM python:3.12-slim
# DejaVu fonts: the ₹ sign in bill PDFs and receipts
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 kraftly
COPY --from=build /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    LOG_FORMAT=json \
    API_HOST=0.0.0.0 \
    API_PORT=8000 \
    RAG_DIR=/tmp/kraftly/rag \
    PHOTO_DIR=/tmp/kraftly/photos
WORKDIR /app
COPY --chown=kraftly:kraftly alembic.ini langgraph.json ./
COPY --chown=kraftly:kraftly app ./app
COPY --chown=kraftly:kraftly migrations ./migrations
COPY --chown=kraftly:kraftly knowledge ./knowledge
COPY --chown=kraftly:kraftly scripts ./scripts
COPY --chown=kraftly:kraftly demo ./demo
USER kraftly
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"
# One worker: background jobs and live updates run in-process (one replica; see docs/production_roadmap.md)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header", "--timeout-graceful-shutdown", "20"]

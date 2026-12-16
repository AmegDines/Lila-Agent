FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    XDG_CACHE_HOME=/opt/chroma_cache \
    ANONYMIZED_TELEMETRY=False \
    CHROMA_TELEMETRY_IMPL=none

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pre-cache ChromaDB's lightweight ONNX DefaultEmbeddingFunction (no PyTorch required).
RUN mkdir -p /opt/chroma_cache \
    && python -c "from chromadb.utils import embedding_functions; ef = embedding_functions.DefaultEmbeddingFunction(); ef(['warmup'])"

COPY app/ ./app/
COPY static/ ./static/

RUN useradd -m -u 1000 sandboxuser \
    && mkdir -p /app/sandbox_vault/cv_store /app/sandbox_vault/chroma_db /tmp/.cache \
    && chown -R sandboxuser:sandboxuser /app/sandbox_vault /home/sandboxuser \
    && chmod -R a+rX /opt/chroma_cache
USER sandboxuser

EXPOSE 8501

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8501", "--proxy-headers"]

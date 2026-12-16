FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/opt/huggingface \
    EMBEDDING_MODEL_PATH=/opt/models/all-MiniLM-L6-v2 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    ANONYMIZED_TELEMETRY=False

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# Sentence Transformers only runs CPU inference here. Install the CPU wheel first so
# pip doesn't add several gigabytes of unused CUDA runtime packages to the image.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu \
    --extra-index-url https://pypi.org/simple torch \
    && pip install --no-cache-dir -r requirements.txt

RUN python -c "from huggingface_hub import snapshot_download; snapshot_download('sentence-transformers/all-MiniLM-L6-v2', local_dir='/opt/models/all-MiniLM-L6-v2')" \
    && python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('/opt/models/all-MiniLM-L6-v2')"

COPY core/ ./core/
COPY static/ ./static/
COPY main.py .

RUN useradd -m -u 1000 sandboxuser \
    && mkdir -p /app/sandbox_vault/cv_store /app/sandbox_vault/chroma_db /tmp/.cache /tmp/torch \
    && chown -R sandboxuser:sandboxuser /app/sandbox_vault /home/sandboxuser \
    && chmod -R a+rX /opt/huggingface /opt/models
USER sandboxuser

EXPOSE 8501

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8501"]

# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src \
    HF_HOME=/app/.cache/huggingface \
    BLUNDERCHESS_DB=/app/data/demo.db \
    BLUNDERCHESS_EVAL=/app/data/eval.json

# Stockfish is only used by the review and MCP paths, but shipping it keeps the
# image honest: the same container can analyse a position.
RUN apt-get update \
    && apt-get install -y --no-install-recommends stockfish \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements-web.txt ./
# CPU wheels keep the image from dragging in CUDA.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-web.txt

# Bake the embedding model into the image so the first hybrid search is not a
# 90 MB download. Public model, no token needed.
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

COPY schema.sql ./
COPY src ./src
COPY data ./data

RUN useradd -m -u 1000 user && chown -R user:user /app
USER user

EXPOSE 7860

CMD ["uvicorn", "blunderchess.web:app", "--host", "0.0.0.0", "--port", "7860"]

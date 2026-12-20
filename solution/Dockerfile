# Build context is the repo root (see docker-compose.yml) so the image can embed the kit's data/.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/app/data
WORKDIR /app/solution
COPY solution/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
# Cross-encoder reranker (level 4 of the NL2SQL example retrieval). Adds about 1 GB (CPU torch) and downloads the
# model from Hugging Face on first use. Build with WITH_RERANKER=1 in solution/.env to enable it.
ARG WITH_RERANKER=0
RUN if [ "$WITH_RERANKER" = "1" ]; then pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu "sentence-transformers==3.*"; fi
COPY data /app/data
COPY solution /app/solution
RUN useradd -m appuser
USER appuser
EXPOSE 8000
CMD ["sh", "-c", "python -m db.bootstrap && exec uvicorn api.main:app --host 0.0.0.0 --port 8000"]

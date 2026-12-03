# Hugging Face Space (Docker SDK) / any container host. Build from the repo root: docker build -f apps/api/Dockerfile .
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HF_HOME=/models FASTEMBED_CACHE_PATH=/models
WORKDIR /srv
COPY apps/api/requirements.txt .
RUN pip install -r requirements.txt
# bake the embedding model into the image so cold starts don't download it
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"
COPY apps/api/app ./app
COPY data ./data
RUN useradd -m app && chown -R app /srv /models
USER app
ENV PORT=7860 TRUST_PROXY=1
EXPOSE 7860
CMD ["sh", "-c", "python -m app.rag.ingest /srv/data/policies && python -m app.serve"]

# Образ веб-сервиса «ИИ-конструктор СИАЛ».
# Готовый индекс RAG (knowledge_base/qdrant_db + tfidf_vectorizer.pkl) входит в образ:
# он собран из PDF-каталогов СИАЛ, которых в репозитории нет (1,1 ГБ).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    FASTEMBED_CACHE_PATH=/app/.fastembed

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Модель эмбеддингов скачивается при сборке только если PRELOAD_DENSE=1 (для Free Tier 512 МБ используется RAG_DENSE=0)
ARG PRELOAD_DENSE=0
RUN if [ "$PRELOAD_DENSE" = "1" ]; then python -c "import rag_qdrant as R; R._get_dense_embedder()" || true; fi

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]

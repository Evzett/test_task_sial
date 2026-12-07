# Запуск и деплой веб-сервиса «ИИ-конструктор СИАЛ»

Веб-сервис — `app.py` (FastAPI) + `web/index.html`. Менеджер загружает PDF или фото чертежа, выбирает
системы, заполнение, цвет, пишет пожелания и получает эскизы, заявку на материал и 4 файла (.xlsx, .docx).
**Демо-режим** (эталонный заказ №1797) работает без API-ключа и без затрат.

## 1. Локально

```bash
pip install -r requirements.txt
cp .env.example .env        # вписать ROUTERAI_API_KEY (или OPENROUTER_API_KEY)
python -m uvicorn app:app --port 8000
```
Открыть http://127.0.0.1:8000. Без ключа работают демо, справочник артикулов и поиск RAG
(без LLM-ответа — только найденные фрагменты каталогов).

Индекс RAG (`knowledge_base/qdrant_db`, `knowledge_base/tfidf_vectorizer.pkl`) собран и лежит в рабочей
папке проекта и в git. **В архив `SIAL_AI_test_task.zip` он не входит** (как и PDF-каталоги `catalog/`, 1,1 ГБ):
из архива калькулятор, демо, справочник артикулов и все три способа работают, а RAG-чат покажет
«индекс не собран». Для RAG возьмите проект из git или положите PDF-каталоги в `catalog/` и соберите индекс:
```bash
python rag_qdrant.py --build
```

## 2. Docker

```bash
docker build -t sial-ai-calc .
docker run -p 8000:8000 -e ROUTERAI_API_KEY=sk-... sial-ai-calc
```
Ключ передаётся переменной окружения; файл `.env` в образ не попадает (`.dockerignore`).

## 3. Render.com (из GitHub, ~10 минут)

1. Залейте проект в приватный репозиторий GitHub. `.env`, `catalog/`, `runs/` исключены в `.gitignore` —
   проверьте `git status` перед первым коммитом: файла `.env` там быть не должно.
2. Render → **New → Blueprint** → выберите репозиторий. `render.yaml` создаст Docker-сервис.
3. В **Environment** впишите `ROUTERAI_API_KEY` (секрет; в репозиторий не коммитить).
4. Тариф: нужно **не меньше 1,5–2 ГБ памяти** — под нагрузкой (поиск по каталогам + эскизы) сервис занимает
   ~1,15 ГБ (замер 07.12.2026). На тарифах с 512 МБ поставьте `RAG_DENSE=0`: RAG будет искать только
   по Sparse TF-IDF (модель эмбеддингов не загружается); расчёты от этого не меняются.
5. Health check: `/api/health`.

## Переменные окружения

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `ROUTERAI_API_KEY` | Ключ RouterAI (оплата картами РФ) для чтения чертежей и RAG-чата | — |
| `OPENROUTER_API_KEY` | Альтернативный провайдер | — |
| `DEFAULT_PROVIDER` | `routerai` или `openrouter` | `routerai` |
| `ROUTERAI_BASE_URL` | Адрес API RouterAI | `https://routerai.ru/api/v1` |
| `RAG_DENSE` | `0` — только Sparse-поиск (для 512 МБ памяти) | `1` |
| `QDRANT_URL`, `QDRANT_API_KEY` | Внешний Qdrant вместо локального на диске | — |

## Проверка перед сдачей

```bash
python -m pytest -q                                          # все тесты
python -m coverage run --source=sial_core -m pytest -q && python -m coverage report   # 100% ядра
python tests/run_mutation.py --workers 8                     # мутационное тестирование (~1 ч)
```

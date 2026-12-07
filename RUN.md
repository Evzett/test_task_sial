# Как запустить «ИИ-конструктор СИАЛ» на своём компьютере

Займёт 10–15 минут. Нужен компьютер с Windows, macOS или Linux и доступ в интернет.

## 1. Что установить заранее

| Что | Где взять | Как проверить |
|---|---|---|
| **Python 3.11–3.14** | https://www.python.org/downloads/ — при установке на Windows отметьте галочку **«Add python.exe to PATH»** | `python --version` |
| **Git** (если берёте проект из GitHub) | https://git-scm.com/downloads | `git --version` |

Команды ниже вводятся в терминале: на Windows — **PowerShell** (Пуск → «PowerShell»),
на macOS — **Терминал**.

## 2. Скачать проект

Из GitHub:
```bash
git clone <адрес репозитория>
cd sial_ai_calc
```
Или распакуйте архив `SIAL_AI_test_task.zip` и перейдите в папку `sial_ai_calc`.

> Из архива не работает только RAG-чат по каталогам: индекс каталогов (64 МБ) лежит только в GitHub.
> Калькулятор, демо и справочник артикулов работают в обоих случаях.

## 3. Установить зависимости

Windows (PowerShell):
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
Если PowerShell пишет «выполнение сценариев отключено», один раз выполните
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` и повторите вторую строку.

macOS / Linux:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```
Установка занимает 3–5 минут. При следующих запусках нужна только строка с `activate`.

## 4. Вписать API-ключ

Ключ нужен, чтобы нейросеть читала чертежи. **Демо-расчёт работает и без ключа** — этот шаг можно
пропустить, если хотите только посмотреть.

1. Скопируйте файл-образец: Windows — `copy .env.example .env`, macOS/Linux — `cp .env.example .env`.
2. Откройте `.env` в Блокноте и замените `sk-ваш_ключ_routerai` на свой ключ RouterAI
   (https://routerai.ru, оплата картами РФ). Сохраните.

Файл `.env` остаётся только у вас: он исключён из git и из архива.

## 5. Запустить

```bash
python -m uvicorn app:app --port 8000
```
Когда в терминале появится `Uvicorn running on http://127.0.0.1:8000`, откройте в браузере
**http://127.0.0.1:8000**. При первом запуске загружается модель поиска по каталогам (~220 МБ) —
первая минута может идти дольше.

Остановить сервер: в окне терминала нажмите **Ctrl + C**.

## 6. Проверить, что всё работает

1. Откроется онбординг — 7 коротких шагов о том, как пользоваться сервисом.
2. Нажмите **«Демо: заказ №1797 без ИИ»** — через пару секунд появятся эскизы, заявка на материал
   и кнопки скачивания 4 файлов. Это бесплатно.
3. Загрузите свой PDF и нажмите **«Рассчитать чертёж»** — около минуты, один платный запрос к нейросети.

Состояние сервиса: http://127.0.0.1:8000/api/health — должно быть `"status":"ok"`, а `has_routerai_key: true`,
если ключ вписан.

## Если что-то не так

| Сообщение | Что сделать |
|---|---|
| `python` не найден | Переустановите Python с галочкой «Add python.exe to PATH» или используйте `py` вместо `python` |
| `address already in use` / порт занят | Запустите на другом порту: `python -m uvicorn app:app --port 8010` и откройте http://127.0.0.1:8010 |
| Ошибка при `pip install` | Обновите pip: `python -m pip install --upgrade pip` и повторите |
| RAG-чат пишет «индекс не собран» | Вы запустили из архива. Возьмите проект из GitHub или положите PDF-каталоги СИАЛ в `catalog/` и выполните `python rag_qdrant.py --build` |
| Предупреждение `InconsistentVersionWarning` от scikit-learn | Не мешает работе: индекс собран на другой версии библиотеки |
| Ошибка про API-ключ при расчёте | Проверьте файл `.env` (шаг 4) и перезапустите сервер |

## Для разработчика

```bash
pip install -r requirements-dev.txt
python -m pytest -q                                   # 243 теста
python -m coverage run --source=sial_core -m pytest -q && python -m coverage report
```
Docker и деплой на Render — в [DEPLOY.md](DEPLOY.md).

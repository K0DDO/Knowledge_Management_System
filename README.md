# Система знаний команды (FastAPI + OpenRouter RAG)

Репозиторий: https://github.com/K0DDO/Knowledge_Management_System

Внутренняя база знаний: документы → векторный поиск фрагментов → связный ответ **только** по найденным фрагментам с цитатами-источниками. Если подходящих фрагментов нет или уверенность низкая — честное «данных недостаточно», `needs_review=true` и причина в истории и аудите.

Отчёт: [`REPORT.md`](REPORT.md) · Скриншоты и схема: [`screenshots/`](screenshots/)

## Как это работает

```
документ (.md / текст)
  └─ нарезка на snippets: абзацы одного раздела склеиваются до ~900 символов,
     к каждому добавляется путь заголовков («Python / ООП»), мусор (---, пустые заголовки) отбрасывается
       └─ Qwen3 Embedding 8B (OpenRouter, 1024 измерения) → вектор в SQLite (snippets.embedding, float32)

вопрос
  └─ вектор вопроса → косинусная близость по ВСЕЙ базе (numpy, индекс в памяти) → top-10 фрагментов
       └─ фрагменты слабее RETRIEVAL_MIN_SCORE отбрасываются; если не осталось ни одного → needs_review
       └─ chat-модель собирает ответ-конспект только из фрагментов и возвращает дословные цитаты
       └─ сервер проверяет каждую цитату: она должна дословно встречаться во фрагменте,
          иначе цитата выбрасывается (выдуманных источников не бывает)
       └─ политика ручной проверки → ответ + sources + needs_review; запись в qa_runs и audit_runs
```

Все документы лежат в **одной** базе `data/kb.db`, поиск всегда идёт по всем фрагментам.

### Когда включается ручная проверка (`needs_review=true`)

| Причина в `qa_runs.error` / `audit_runs.error` | Когда |
|---|---|
| `no_relevant_snippets (best_score=… < min_score=…)` | не нашли подходящих фрагментов |
| `knowledge_base_empty` | в базе нет документов |
| `no_sources` | у ответа не осталось проверенных цитат |
| `confidence_low` | модель оценила уверенность как low |
| `model_flagged_needs_review` | модель отметила, что ответ требует домыслов |
| `answer_admits_missing_data` | в тексте ответа сказано, что в контексте нет данных |
| `embedding_error: …` / `llm_error: …` | сбой OpenRouter |

В этих случаях ответ начинается с «Данных недостаточно для ответа по базе знаний. Требуется ручная проверка.». Инварианты из ТЗ соблюдаются всегда: `needs_review=false` ⇒ `sources` не пуст; пустые `sources` ⇒ `needs_review=true`.

## Быстрый старт

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS/Linux
pip install -r requirements.txt
copy .env.example .env          # затем вписать OPENROUTER_API_KEY
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Веб-панель: http://127.0.0.1:8000 (вкладки «Документы», «Вопросы», «История»). Swagger: http://127.0.0.1:8000/docs

Через Docker:

```bash
copy .env.example .env   # вписать OPENROUTER_API_KEY
docker compose up --build
```

База внутри volume `kb_data` (`DATABASE_PATH=/data/kb.db`).

Основные настройки `.env`:

| Переменная | По умолчанию | Смысл |
|---|---|---|
| `OPENROUTER_EMBED_MODEL` | `qwen/qwen3-embedding-8b` | модель векторов |
| `EMBED_DIMENSIONS` | `1024` | размерность векторов |
| `OPENROUTER_CHAT_MODEL` | `google/gemini-3.1-flash-lite` | модель ответа |
| `RETRIEVAL_TOP_K` | `10` | сколько фрагментов отдаём модели |
| `RETRIEVAL_MIN_SCORE` | `0.45` | минимальная косинусная близость фрагмента |
| `IMPORT_CONCURRENCY` | `8` | параллельных документов при импорте |

После смены embedding-модели, размерности или настроек нарезки выполните `python scripts/reindex_kb.py`.

## Загрузка документов

Способы:

1. веб-панель → вкладка «Документы» → форма;
2. API: `POST /kb/documents`;
3. тестовый набор: `python scripts/seed_kb.py`;
4. массовый импорт Markdown (см. ниже).

### Импорт Markdown-файлов и архивов

Папка приёма: `import_inbox/`.

1. Положите туда:
   - архив `.zip` / `.tar` / `.tar.gz` / `.tgz` (вложенные папки допустимы), или
   - папку / отдельные `.md` файлы.
2. Запустите:

```bash
python scripts/import_inbox.py
python scripts/import_inbox.py --concurrency 12
python scripts/import_inbox.py --force
```

Что делает скрипт:

- распаковывает архивы в `import_inbox/_extracted/`;
- переносит сами архивы в `import_inbox/_done/`;
- рекурсивно находит все `.md`;
- `title` = **имя файла без расширения** (заголовки из markdown не используются);
- режет текст на snippets, считает embeddings и пишет всё в **одну** базу `data/kb.db`.

Нужен `OPENROUTER_API_KEY` в `.env`. Документы с уже существующим `title` пропускаются; `--force` загружает повторно. Работающий сервер подхватывает новые фрагменты автоматически.

Импорт из произвольного пути:

```bash
python scripts/import_md.py path\to\folder
python scripts/import_md.py path\to\file.md
```

### Удаление базы знаний

Перед сбросом **остановите сервер** (иначе файл `data/kb.db` может быть занят).

```bash
# полностью удалить текущую базу (documents, snippets, qa_runs, audit_runs)
python scripts/reset_kb.py --yes

# удалить и сразу создать пустую схему таблиц
python scripts/reset_kb.py --yes --recreate
```

После удаления загрузите документы заново (`seed_kb` / `import_inbox` / форма в UI).

### Переиндексация (без удаления документов)

Если сменили embedding-модель, `EMBED_DIMENSIONS` или настройки нарезки:

```bash
python scripts/reindex_kb.py
python scripts/reindex_kb.py --concurrency 12
```

Тексты документов сохраняются; пересобираются только `snippets` и векторы.

## API

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/kb/documents` | добавить документ `{title, text}` → `{status:"ok", document_id}`; 422 при пустых/слишком длинных полях |
| GET | `/kb/documents` | витрина: `[{id, title, created_at}]` |
| GET | `/kb/documents/{id}` | текст документа (для «Открыть документ») |
| POST | `/kb/ask` | `{question}` → `{answer, sources:[{document_id, quote}], needs_review}` |
| POST | `/ai/answer_with_sources` | `{question, context}` → строгий JSON `{answer, sources:[{quote}], confidence, needs_review}` |
| GET | `/kb/qa?needs_review=true&limit=100` | история вопросов |
| GET | `/kb/qa/{id}` | карточка вопроса: ответ, источники, причина ручной проверки |
| GET | `/audit/runs?limit=100` | журнал аудита |
| GET | `/kb/export/documents?fmt=json\|csv` | экспорт витрины документов |
| GET | `/kb/export/qa?fmt=json\|csv` | экспорт истории вопросов (есть фильтр `needs_review`) |
| GET | `/kb/export/audit?fmt=json\|csv` | экспорт журнала аудита |

Экспорт также доступен кнопками в веб-панели (Документы / История).

Каждая команда (включая отклонённые запросы) пишет строку в `audit_runs`: `action`, `input`, `output`, `status` (`ok` / `needs_review` / `error`), `error`, `duration_ms`. Для `/kb/ask` в `output.debug` сохраняются оценки близости найденных фрагментов.

### Мини-примеры curl

macOS/Linux (в Windows PowerShell используйте `curl.exe` и экранируйте кавычки или Swagger `/docs`):

```bash
curl -s -X POST http://127.0.0.1:8000/kb/documents \
  -H "Content-Type: application/json" \
  -d '{"title":"Правила работы команды","text":"Команда работает с 10:00 до 19:00 по Москве в будние дни."}'
# {"status":"ok","document_id":"…"}

curl -s -X POST http://127.0.0.1:8000/kb/ask \
  -H "Content-Type: application/json" \
  -d '{"question":"До скольки работает команда?"}'
# {"answer":"Команда работает по будням с 10:00 до 19:00 по Москве.","sources":[{"document_id":"…","quote":"…"}],"needs_review":false}

curl -s -X POST http://127.0.0.1:8000/ai/answer_with_sources \
  -H "Content-Type: application/json" \
  -d '{"question":"До скольки работает команда?","context":"Команда работает с 10:00 до 19:00 по Москве в будние дни."}'
# {"answer":"…","sources":[{"quote":"с 10:00 до 19:00 по Москве"}],"confidence":"high","needs_review":false}
```

## Тесты

- `tests_data/kb_documents.jsonl` — 5 документов (22–42 строки);
- `tests_data/kb_questions.jsonl` — 10 вопросов: 7 с ответом в базе, 3 без.

```bash
python scripts/run_acceptance.py   # приёмка через реальный OpenRouter на отдельной базе data/acceptance.db
python -m pytest tests -q          # офлайн-тесты инвариантов (OpenRouter подменён заглушкой)
```

`run_acceptance.py` проверяет все критерии приёмки: документы видны в витрине, 7 вопросов дают ответ с источниками, 3 — `needs_review=true` и «данных недостаточно», `qa_runs`/`audit_runs` содержат запросы и причины, `/ai/answer_with_sources` возвращает строгий JSON.

### Где база и как посмотреть аудит

- Локально: `data/kb.db` (файл в git не входит, создаётся при запуске).
- Docker: volume `kb_data`, путь внутри контейнера `/data/kb.db`.
- История вопросов: вкладка «История» или `GET /kb/qa`.
- Аудит: `GET /audit/runs`, кнопка «Аудит JSON» или `GET /kb/export/audit?fmt=json`.

### Как воспроизвести ручную проверку

Вопрос, которого нет в базе, например:

```bash
curl -s -X POST http://127.0.0.1:8000/kb/ask \
  -H "Content-Type: application/json" \
  -d '{"question":"Как настроить VPN для удалённого доступа из другой страны?"}'
```

Ожидаемо: `needs_review=true`, ответ «данных недостаточно», причина в `qa_runs.error` и в карточке истории. То же покрывают 3 вопроса с `expected_needs_review=true` в `tests_data/kb_questions.jsonl` и скрипт `python scripts/run_acceptance.py`.

## Доказательства (скриншоты)

Папка [`screenshots/`](screenshots/): витрина, создание/открытие документа, успешный ответ с источниками, needs_review, история с причиной, фильтр, экспорт JSON, аудит, схема архитектуры.

| № | Вопрос | expected_needs_review | Почему | Документ-опора |
|---|---|---|---|---|
| 1 | Часы работы и время ответа на внутренние запросы | false | 10:00–19:00 МСК, ответ до 2 часов | Правила работы команды |
| 2 | Что делать новичку в первую неделю, кто такой buddy | false | онбординг и определение buddy | Правила работы команды, Словарь терминов |
| 3 | Как узнать статус заказа, какие бывают статусы | false | раздел FAQ про статус | Частые вопросы клиентов |
| 4 | Срок возврата и срок возврата денег | false | 14 дней / до 10 рабочих дней | Частые вопросы клиентов |
| 5 | Шаблон при задержке доставки | false | есть готовый шаблон | Шаблоны ответов |
| 6 | Что такое needs review и snippet | false | определения в словаре | Словарь терминов |
| 7 | Шаги запуска задачи и поля тикета | false | описан процесс по шагам | Процесс запуска задачи |
| 8 | Размер компенсации за опоздание курьера | true | политики компенсаций нет | — |
| 9 | Настройка VPN из другой страны | true | про VPN документов нет | — |
| 10 | Сколько дней отпуска согласовывать у CEO | true | такого правила нет | — |

## Структура

```
app/
  main.py        FastAPI, аудит ошибок валидации, статика
  routes_kb.py   /kb/* и /audit/runs
  routes_ai.py   /ai/answer_with_sources
  ai_client.py   OpenRouter: embeddings, chat, повторы при сбоях
  chunking.py    нарезка текста/Markdown на snippets
  retrieval.py   векторный индекс в памяти, поиск, проверка цитат
  review.py      правила ручной проверки
  importer.py    параллельный импорт и переиндексация
  db.py, audit.py, models.py, config.py
static/          веб-панель
scripts/         import_inbox, import_md, seed_kb, reindex_kb, reset_kb, run_acceptance
tests/           офлайн-тесты
tests_data/      jsonl для приёмки
import_inbox/    папка для архивов с .md
data/            SQLite (в git не входит)
```

# Отчёт по проекту

## Название выбранного проекта
Система знаний команды (поиск по своим данным + память) — Knowledge Management System.

Репозиторий: https://github.com/K0DDO/Knowledge_Management_System

## Ценность (для кого и зачем)
Для новичка, оператора поддержки и тимлида: быстро получать ответы по внутренним материалам с цитатами-источниками, не додумывая факты. Экономит время на онбординг и повторные вопросы, держит единую точку правды и аудит.

## 3 сценария пользователя
1. Пользователь загружает документы → они появляются в списке витрины.
2. Пользователь задаёт вопрос → получает связный ответ и цитаты-источники.
3. Пользователь задаёт вопрос без подходящих фрагментов / с низкой уверенностью → «данных недостаточно», `needs_review=true`, причина в истории и аудите.

## Точки доступа API (список)
- `POST /kb/documents` — добавить документ
- `GET /kb/documents` — витрина документов
- `GET /kb/documents/{id}` — открыть текст документа
- `POST /kb/ask` — вопрос к базе знаний
- `POST /ai/answer_with_sources` — ИИ-операция со строгим JSON
- `GET /kb/qa`, `GET /kb/qa/{id}` — история и карточка вопроса
- `GET /audit/runs` — журнал аудита
- `GET /kb/export/documents|qa|audit` — экспорт JSON/CSV

## Схема данных (таблицы)
- `documents` — id, created_at, title, text
- `snippets` — id, created_at, document_id, snippet_text, embedding
- `qa_runs` — id, created_at, question, answer, sources_json, needs_review, error
- `audit_runs` — id, created_at, action, input, output, status, error, duration_ms

## ИИ-операция
### Схема JSON
```json
{
  "answer": "string",
  "sources": [{"quote": "string", "fragment": 1}],
  "confidence": "high|medium|low",
  "needs_review": false
}
```
Публичный контракт `/ai/answer_with_sources` после нормализации:
```json
{
  "answer": "string",
  "sources": [{"quote": "string"}],
  "confidence": "high|medium|low",
  "needs_review": false
}
```

### Температура
`0.1` (детерминированный ответ по контексту).

### Когда нужна ручная проверка
- не найдены релевантные фрагменты;
- `confidence=low`;
- нет проверенных цитат;
- модель отметила `needs_review`;
- ответ признаёт отсутствие данных;
- сбой embedding/LLM.

## Память/контекст (если есть): что хранится и как используется
Документы режутся на snippets, для каждого считается embedding (Qwen3 Embedding 8B, 1024 dim). При вопросе: embedding вопроса → cosine top-K → chat-модель собирает ответ только по найденным фрагментам. История вопросов и аудит хранятся в SQLite.

## Контроль качества: что валидируется на входе/выходе
- Вход: непустые title/text/question, лимиты длины.
- Выход ИИ: строгий JSON, confidence ∈ {high,medium,low}.
- Цитаты проверяются на дословное вхождение во фрагмент.
- Инварианты: `needs_review=false` ⇒ sources не пуст; пустые sources ⇒ `needs_review=true`.
- Каждый запуск пишется в `audit_runs`; причины review — в `qa_runs.error`.

## План внедрения за 1 день
1. Клонировать репозиторий, создать `.env` из `.env.example`, вписать `OPENROUTER_API_KEY`.
2. `pip install -r requirements.txt` или `docker compose up --build`.
3. Загрузить материалы: форма в UI / `python scripts/seed_kb.py` / `python scripts/import_inbox.py`.
4. Проверить 2–3 вопроса и один «нет данных», посмотреть историю и экспорт.
5. При смене модели embeddings: `python scripts/reindex_kb.py`.

## Мини-экономика
- Embedding Qwen3 Embedding 8B: порядка $0.01 / 1M tokens; для курсовой базы (тысячи snippets) — копейки.
- Chat Gemini 3.1 Flash Lite: ~$0.25 / 1M input, ~$1.50 / 1M output; один вопрос — доли цента.
- Инфраструктура: SQLite + один контейнер FastAPI, без отдельного vector DB.
- Экономия: минуты поиска по разрозненным файлам → секунды ответа с источниками; меньше повторных эскалаций на тимлида.

## Риски и меры снижения (минимум 5)
1. Галлюцинации модели → ответ только по context, проверка цитат, needs_review.
2. Утечка секретов → `.env` в gitignore, `.env.example` без ключей, Docker не копирует `.env` в образ.
3. Нестабильность API / 404 модели → retries, актуальная модель в `.env`, ошибка пишется в audit.
4. Плохой retrieval (шумные snippets) → улучшенный chunking, порог min_score, title в embedding-input.
5. Раздувание БД → float32 BLOB + 1024 dim вместо JSON 4096.
6. Невоспроизводимый запуск → Dockerfile/compose, README ≤ 10 минут, acceptance-скрипт.
7. Пустые/слишком длинные входы → валидация 422 + запись в audit.

## 3 строки для портфолио (проблема/решение/результат)
- Проблема: знания команды размазаны по файлам, одни и те же вопросы повторяются, опасно додумывать ответы.
- Решение: FastAPI + SQLite RAG с векторным поиском, ответом только по фрагментам, цитатами и аудитом.
- Результат: веб-панель с документами/вопросами/историей; 7/3 тестовых сценария проходят; ручная проверка и экспорт фиксируются.

## Как запустить (ссылка на README)
https://github.com/K0DDO/Knowledge_Management_System/blob/main/README.md

## Демонстрация (ссылка на видео)
- Демо продукта (2–4 мин): прикреплено к уроку
- Защита (5–7 мин): прикреплена к уроку
- Репозиторий: https://github.com/K0DDO/Knowledge_Management_System
- Скриншоты доказательств: https://github.com/K0DDO/Knowledge_Management_System/tree/main/screenshots
- Схема архитектуры: https://github.com/K0DDO/Knowledge_Management_System/blob/main/screenshots/architecture.svg

## Сложности и как решал(а)
- Медленный поиск на большой базе и «мета-ответы» вместо конспекта → переиндексация (1024 dim, numpy index), новый chunking и промпт.
- Снятая с OpenRouter chat-модель → замена на `google/gemini-3.1-flash-lite`.
- Риск подмены источников → строгая верификация цитат по фрагментам.

## План развития
- Загрузка файлов прямо из UI (drag-and-drop zip/md).
- Reranker и гибридный поиск (BM25 + vectors).
- Роли/права и мультикомандные пространства.
- UI просмотра audit_runs и фильтра по action/status.
- Локальные embeddings для офлайн-режима.

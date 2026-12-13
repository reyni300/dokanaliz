# ДокАнализ — сервис разбора документов

Самостоятельный сервис: принимает финансовый документ (PDF, PNG, JPG) по
HTTP, сразу отдаёт **ID разбора**, распознаёт документ в фоне и хранит
результат под этим ID. Результат — значения полей и их координаты на
странице, пиксель в пиксель с картинкой страницы.

Кто вызывает сервис — веб-интерфейс, другая система или консольный скрипт —
сервису неважно: все общаются с ним только через API.

- **API и формат результата:** [docs/parser_api.md](docs/parser_api.md)
- **Веб-интерфейс:** папка [document-classification-system](../document-classification-system) этого же репозитория

## Как устроен разбор

```
файл ──▶ POST /api/v1/parses ──▶ { "id": "…" }          (сразу)
                 │
                 ▼  очередь, по одному документу
   OCR (Tesseract) → модель (Ollama mistral) → правила по координатам
                 │
                 ▼
     data/parses/<id>/result.json, page-N.png
     data/parses/<id>/ocr_raw.json   ← сырой ответ OCR, сразу после распознавания
                 ▲
GET /api/v1/parses/<id> ──▶ статус; готово — результат с координатами
GET /api/v1/parses/<id>/raw ──▶ сырой JSON: что распознал Tesseract, до обработки
```

Перед распознаванием с листа убираются цветные чернила — синяя печать и
подпись (`ocr.remove_color_ink` в config.yaml, по умолчанию включено; порог —
`ocr.color_ink_chroma`, 45). Иначе Tesseract читает их как буквы. Чёрный текст,
в том числе под печатью, остаётся; картинка страницы в просмотре — цветная,
как была. Работает для PDF; у PNG/JPG цвет может теряться ещё на предобработке.

Без модели (`llm=off` при отправке) поля собирают только правила — разбор в
20+ раз быстрее; по замерам модель занимает 85–90% времени.

## Запуск

Нужен Docker с Compose. Ollama с моделью `mistral` — по желанию.

```bash
mkdir -p data/parses
docker compose up --build
curl http://localhost:8000/api/v1/health
```

Проверка из консоли:

```bash
docker compose exec parser python tools/parse_client.py submit data/баланс.pdf --wait
```

Вместе с веб-интерфейсом сервис запускается из папки
document-classification-system (см. [README](../README.md) в корне).

## Тесты

```bash
docker compose run --rm -v "$PWD":/app parser python -m unittest discover -s tests -t .
```

OCR и модель в тестах подменяются; оркестратор, правила, поиск координат,
хранилище, очередь и API — настоящие.

## Структура

```
parser_service/     HTTP API, очередь, хранилище, сборка результата
  api.py            адреса /api/v1
  pipeline.py       разбор документа: OCR → модель → правила → координаты
  field_locator.py  поиск OCR-блоков, на которых стоит значение поля
  result_schema.py  формат результата (schema_version)
  storage.py        data/parses/<id>/: исходник, статус, результат, страницы
  worker.py         очередь и фоновый обработчик
ocr/                распознавание (Tesseract, сетка бланка, перечитывание ячеек)
llm/                работа с моделью (Ollama)
rule_fields.py      извлечение полей правилами по координатам
orchestrator/       порядок шагов разбора одного документа
agents/             категория и проверка записи
preprocessing/, translation/   подготовка изображения и текста
tools/parse_client.py  консольный потребитель API
tests/              тесты
docs/parser_api.md  API и формат результата
```

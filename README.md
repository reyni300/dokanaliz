# ДокАнализ — прототип интеллектуальной ИС для сбора и анализа финансовых документов

**Автор:** Дудич Даниил Сергеевич
**Специальность:** 6-05-0611-03 «Искусственный интеллект»
**Группа:** СДП-ИИ-231
**Курсовая работа:** «Разработка прототипа интеллектуальной ИС для сбора и анализа финансовых документов»

## Описание

Система принимает скан или PDF финансового документа (бухгалтерский баланс,
отчет о прибылях и убытках, отчет о движении денежных средств), распознает его
и извлекает таблицу: коды строк, названия и значения по графам. Для каждого
значения выдаются координаты на изображении страницы, поэтому в просмотре оно
подсвечивается ровно на своем месте на скане.

Возможности:

- разбор документа по API: файл → ID разбора → результат в JSON с координатами;
- просмотр: скан и результат рядом, подсветка значений, слои (слова OCR, таблица, необработанное);
- журнал правок: что сервис исправил после распознавания, где и почему;
- поиск повреждений скана (клякса, маркер, надрыв) и список пострадавших значений;
- сверка с эталоном: процент верных значений и ошибки на листе;
- работа без языковой модели и без интернета (модель Ollama/Mistral — по желанию).

Технологии: Python 3.12, Flask, Tesseract OCR, OpenCV, HTML/JS, Docker.

![Просмотр разбора](docs/screenshots/prosmotr.png)

| Журнал правок | Повреждения скана |
|---|---|
| ![Журнал правок](docs/screenshots/zhurnal-pravok.png) | ![Повреждения](docs/screenshots/povrezhdeniya.png) |

| Страница разбора | Сверка с эталоном |
|---|---|
| ![Разбор](docs/screenshots/razbor.png) | ![Сверка](docs/screenshots/sverka-s-etalonom.png) |

## Структура

```
dokanaliz-parser/                 сервис разбора: OCR, таблица, правила, API (порт 8000)
document-classification-system/   веб-интерфейс: загрузка и просмотр (порт 5000)
примеры/документы/                PDF для проверки
примеры/эталоны/                  верные значения к ним (для сверки)
docs/screenshots/                 скриншоты
requirements.txt                  все библиотеки Python
```

API и формат результата: [dokanaliz-parser/docs/parser_api.md](dokanaliz-parser/docs/parser_api.md).

## 🛠 Требования

- **Вариант 1 (проще):** Docker и Docker Compose 2.20+ (Linux, Windows с Docker Desktop, macOS).
- **Вариант 2:** Python 3.12 (подойдет 3.11+), pip, Tesseract OCR с русским языком и poppler:
  ```bash
  sudo apt install tesseract-ocr tesseract-ocr-rus poppler-utils
  ```
  (Windows: установить [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) с языком rus
  и [poppler](https://github.com/oschwartz10612/poppler-windows), добавить их в PATH.)

## 🚀 Как запустить

1. Клонируйте репозиторий:
   ```bash
   git clone https://github.com/reyni300/dokanaliz.git
   cd dokanaliz
   ```

2. **Вариант 1 — Docker** (зависимости ставятся в контейнерах сами):
   ```bash
   cd document-classification-system
   docker compose up -d --build
   ```
   На Linux, чтобы файлы разборов принадлежали вам, а не root:
   `UID=$(id -u) GID=$(id -g) docker compose up -d --build`.

   **Вариант 2 — без Docker:**
   ```bash
   python3 -m venv venv
   source venv/bin/activate          # Windows: venv\Scripts\activate
   pip install -r requirements.txt

   # терминал 1 — сервис разбора
   cd dokanaliz-parser
   python -m parser_service

   # терминал 2 — веб-интерфейс (venv тоже активировать)
   cd document-classification-system
   python -m web_client
   ```

3. Откройте http://localhost:5000, перетащите PDF из `примеры/документы`,
   поставьте галочку «Без модели» и нажмите «Разобрать». Проверка сервиса:
   http://localhost:8000/api/v1/health.

4. Сверка с эталоном: в просмотре «Слои ▾» → «Сверка с эталоном» →
   «Загрузить эталон», файл с тем же именем из `примеры/эталоны`.

Первый разбор документа из 2 страниц занимает около 30–60 секунд.

## Тесты

```bash
pip install pytest
cd dokanaliz-parser && python -m pytest tests            # 210 тестов
cd ../document-classification-system && python -m pytest tests   # 28 тестов
```

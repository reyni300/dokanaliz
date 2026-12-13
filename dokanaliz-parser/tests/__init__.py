"""
Тесты сервиса разбора.

Запуск из корня репозитория:
    python -m unittest discover -s tests -t .
или в контейнере:
    docker compose run --rm -v "$PWD":/app parser python -m unittest discover -s tests -t .

Сторонних зависимостей для запуска тестов нет: если пакетов ollama или
deep_translator не установлено (например, вне контейнера), вместо них
подставляются заглушки — тестам сеть и модель не нужны.
"""

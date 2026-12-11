"""Локальный запуск без PostgreSQL/Redis: SQLite + безопасные дефолты.

Используется для прогона тестов и локального dev-сервера (`runserver`) в среде,
где нет Docker/PostgreSQL. Продакшн по-прежнему работает через config.settings.prod.
База SQLite кладётся во временный каталог, чтобы не писать в рабочую папку.
"""
import os
import tempfile
from pathlib import Path

# Обязательные в base.py переменные задаём безопасными дефолтами до импорта.
os.environ.setdefault("DJANGO_SECRET_KEY", "local-dev-secret-key")
os.environ.setdefault("AIRFLOW_API_TOKEN", "local-dev-airflow-token")

from .base import *  # noqa: E402,F401,F403

DEBUG = True
ALLOWED_HOSTS = ["*"]

# Локальная БД — фиксированный абсолютный файл (запись в каталог проекта песочницей запрещена,
# а temp-каталог может отличаться между процессами — держим один стабильный файл).
_LOCAL_DB = r"C:\Users\user\AppData\Local\Temp\dsh-Odd7uq\catalog_service.sqlite3"
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _LOCAL_DB,
    }
}

# Загружаемые файлы (Excel и файлы ошибок) — во временный каталог,
# чтобы не писать в рабочую папку, недоступную серверу в песочнице.
MEDIA_ROOT = str(Path(tempfile.gettempdir()) / "catalog_service_media")

# Локально задачи Celery выполняем синхронно (без Redis-брокера).
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

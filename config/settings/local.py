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

# Локальная БД — единый стабильный файл вне temp-каталогов задач (они разные у процессов),
# вне каталога проекта (запись туда песочницей запрещена). Переопределяется через CS_DB_PATH.
import os as _os
_CS_DB = _os.environ.get("CS_DB_PATH", r"C:\Users\user\catalog_service_data\catalog_service.sqlite3")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _CS_DB,
    }
}

# Загружаемые файлы (Excel и файлы ошибок) — во временный каталог,
# чтобы не писать в рабочую папку, недоступную серверу в песочнице.
MEDIA_ROOT = str(Path(tempfile.gettempdir()) / "catalog_service_media")

# Локально задачи Celery выполняем синхронно (без Redis-брокера).
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

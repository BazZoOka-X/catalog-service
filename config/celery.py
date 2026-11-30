# config/celery.py
import os
from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")
app = Celery("catalogs")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()



app.conf.beat_schedule = {
    "check-stale-rows-daily": {
        "task": "catalogs.tasks.check_stale_rows",
        "schedule": crontab(hour=9, minute=0),  # 09:00 МСК, если TZ=Europe/Moscow
    },
}
app.conf.timezone = "Europe/Moscow"
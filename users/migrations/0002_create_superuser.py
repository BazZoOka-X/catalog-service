# users/migrations/0002_create_superuser.py
import os
from django.contrib.auth.hashers import make_password
from django.db import migrations


def create_superuser(apps, schema_editor):
    User = apps.get_model("users", "User")
    username = os.environ.get("DJANGO_SUPERUSER_USERNAME")
    password = os.environ.get("DJANGO_SUPERUSER_PASSWORD")
    email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "")

    if not username or not password:
        print("[users] DJANGO_SUPERUSER_* не заданы — админ не создан.")
        return
    if User.objects.filter(username=username).exists():
        print(f"[users] Пользователь {username} уже существует — пропуск.")
        return
    User.objects.create(
        username=username,
        email=email,
        password=make_password(password),
        is_staff=True,
        is_superuser=True,
    )
    print(f"[users] Создан суперпользователь {username}. СМЕНИТЕ ПАРОЛЬ!")


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [("users", "0001_initial")]
    operations = [migrations.RunPython(create_superuser, noop)]
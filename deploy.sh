#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "==> Подтягиваю код"
git pull --ff-only

echo "==> Собираю образы"
docker compose build

echo "==> Поднимаю БД и Redis"
docker compose up -d db redis

echo "==> Применяю миграции"
docker compose run --rm web python manage.py migrate --noinput

echo "==> Поднимаю остальные сервисы"
docker compose up -d

echo "==> Перезапускаю nginx (обновить IP контейнера web)"
docker compose restart nginx

echo "==> Статус"
docker compose ps

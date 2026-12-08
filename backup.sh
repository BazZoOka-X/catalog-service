#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

BACKUP_DIR="${BACKUP_DIR:-./backups}"
KEEP="${KEEP:-14}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"

# загрузить переменные из .env (нужны POSTGRES_*)
if [ -f .env ]; then
  set -a; . ./.env; set +a
fi

echo "==> Бэкап БД (PostgreSQL)"
docker compose exec -T -e PGPASSWORD="$POSTGRES_PASSWORD" db \
  pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > "$BACKUP_DIR/db_${TIMESTAMP}.sql.gz"

echo "==> Бэкап media (загруженные файлы)"
if docker compose cp web:/app/media "$BACKUP_DIR/media_${TIMESTAMP}" 2>/dev/null; then
  tar -czf "$BACKUP_DIR/media_${TIMESTAMP}.tar.gz" -C "$BACKUP_DIR" "media_${TIMESTAMP}"
  rm -rf "$BACKUP_DIR/media_${TIMESTAMP}"
else
  echo "media пуст — пропущено"
fi

echo "==> Оставляю последние $KEEP бэкапов каждого типа"
ls -1t "$BACKUP_DIR"/db_*.sql.gz 2>/dev/null | tail -n +$((KEEP+1)) | xargs -r rm -f
ls -1t "$BACKUP_DIR"/media_*.tar.gz 2>/dev/null | tail -n +$((KEEP+1)) | xargs -r rm -f

echo "==> Готово:"
ls -1t "$BACKUP_DIR" | head

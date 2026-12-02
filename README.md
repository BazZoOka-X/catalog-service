# Catalog Service

Сервис ведения справочников вместо Excel-файлов: структура (справочники и колонки), строки, импорт из Excel, API для обмена с DWH.

## Локальный запуск (без Docker/PostgreSQL)

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
DJANGO_SETTINGS_MODULE=config.settings.local .venv/Scripts/python manage.py migrate
DJANGO_SETTINGS_MODULE=config.settings.local .venv/Scripts/python manage.py runserver
```

Тесты: `DJANGO_SETTINGS_MODULE=config.settings.local python -m pytest`

## Развёртывание на ВМ (Yandex Cloud)

1. Установите Docker Engine + docker compose plugin + git.
2. Склонируйте репозиторий и перейдите в папку.
3. Создайте `.env` из `.env.example` (секреты, `DJANGO_ALLOWED_HOSTS`, SMTP и т.д.).
4. Положите TLS-сертификаты в `certs/fullchain.pem` и `certs/privkey.pem` (см. ниже).
5. `chmod +x deploy.sh && ./deploy.sh`
6. Проверьте: `docker compose ps` и `curl https://<домен>/api/health`.

### HTTPS-сертификат

- **Yandex Certificate Manager** (через Load Balancer), либо
- **Let's Encrypt (certbot)** прямо на ВМ:

```bash
sudo apt install certbot python3-certbot-nginx
sudo certbot certonly --nginx -d ваш-домен.ru
# скопировать fullchain.pem и privkey.pem в ./certs/
```

### Обновление

```bash
./deploy.sh
```

### Бэкапы

```bash
chmod +x backup.sh
./backup.sh
```

Создаёт дампы БД (`backups/db_*.sql.gz`) и загруженных файлов (`backups/media_*.tar.gz`), оставляя последние 14 копий. Для ежедневного бэкапа добавьте в cron:

```cron
0 3 * * * cd /path/to/catalog-service && ./backup.sh >> backups/backup.log 2>&1
```

Восстановление БД:

```bash
gunzip -c backups/db_20261201_030000.sql.gz | docker compose exec -T db psql -U catalogs catalogs
```

## Структура

- `config/` — настройки Django (base/dev/prod/local), Celery.
- `catalogs/` — модели, API (django-ninja), вьюхи, импорт Excel, валидация, уведомления, тесты.
- `users/` — кастомная модель пользователя.
- `nginx/` — конфиг reverse-proxy (static/media + HTTPS).
- `docker-compose.yml` — db, redis, web (gunicorn), worker, beat, nginx.

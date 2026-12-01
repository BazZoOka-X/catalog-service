import logging
import requests
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

logger = logging.getLogger(__name__)


def send_stale_rows_email(catalog, rows_count: int, oldest_dt) -> bool:
    """Письмо ответственному о зависших незаполненных строках."""
    if not catalog.notification_email:
        logger.info("catalog %s: notification_email пуст, письмо не отправлено", catalog.code)
        return False

    subject = f"[Catalog Service] Зависшие строки в «{catalog.name}»"
    body = (
        f"В справочнике «{catalog.name}» ({catalog.code}) обнаружены незаполненные строки,\n"
        f"которые не менялись дольше {catalog.stale_days} дн.\n\n"
        f"Количество: {rows_count}\n"
        f"Самая старая строка обновлена: {oldest_dt:%d.%m.%Y %H:%M} (МСК)\n\n"
        f"Открыть: /catalogs/{catalog.code}/?status=incomplete\n"
    )
    try:
        send_mail(
            subject=subject,
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[catalog.notification_email],
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception("catalog %s: ошибка отправки email", catalog.code)
        return False


def send_stale_rows_bitrix(catalog, rows_count: int, oldest_dt) -> bool:
    """Задача в Битрикс24 ответственному."""
    if not catalog.bitrix_responsible_id:
        logger.info("catalog %s: bitrix_responsible_id пуст", catalog.code)
        return False

    # webhook справочника имеет приоритет, иначе — глобальная настройка
    webhook = catalog.notification_bitrix_webhook or settings.BITRIX_WEBHOOK_URL
    if not webhook:
        logger.warning("catalog %s: Bitrix webhook не задан", catalog.code)
        return False

    url = webhook.rstrip("/") + "/tasks.task.add.json"
    payload = {
        "fields": {
            "TITLE": f"Заполнить справочник «{catalog.name}»: {rows_count} строк",
            "DESCRIPTION": (
                f"Незаполненных строк: {rows_count}\n"
                f"Самая старая обновлена: {oldest_dt:%d.%m.%Y %H:%M}\n"
                f"Открыть: /catalogs/{catalog.code}/?status=incomplete"
            ),
            "RESPONSIBLE_ID": catalog.bitrix_responsible_id,
            "DEADLINE": (timezone.now() + timezone.timedelta(days=3)).isoformat(),
        }
    }
    try:
        resp = requests.post(url, json=payload, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            logger.error("Bitrix вернул ошибку: %s", data["error"])
            return False
        return True
    except requests.RequestException:
        logger.exception("catalog %s: ошибка запроса в Bitrix", catalog.code)
        return False


def notify_stale_rows(catalog, rows_count: int, oldest_dt) -> dict:
    """Шлёт и email, и битрикс (если настроены). Возвращает отчёт."""
    return {
        "email": send_stale_rows_email(catalog, rows_count, oldest_dt),
        "bitrix": send_stale_rows_bitrix(catalog, rows_count, oldest_dt),
    }
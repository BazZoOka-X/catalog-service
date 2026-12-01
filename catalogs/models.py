import uuid
from django.conf import settings
from django.contrib.postgres.fields import JSONField
from django.db import models
import hashlib
import json
import uuid
from django.db import models



class Catalog(models.Model):
    """Справочник (например, «Контрагенты», «Номенклатура»)."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        ACTIVE = "active", "Активен"
        ARCHIVED = "archived", "Архив"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.SlugField(max_length=100, unique=True)  # для API/Airflow
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)

    # Настройки оповещений (3.20)
    notification_email = models.EmailField(blank=True)
    notification_bitrix_webhook = models.URLField(blank=True)
    bitrix_responsible_id = models.BigIntegerField(null=True, blank=True)  # ID ответственного в Битрикс24
    stale_days = models.PositiveSmallIntegerField(default=2)  # «нет изменений N суток»

    # Настройки блокировки редактирования (3.15)
    edit_block_start = models.TimeField(null=True, blank=True)  # 08:00
    edit_block_end = models.TimeField(null=True, blank=True)    # 09:00

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class CatalogColumn(models.Model):
    """Описание колонки справочника (схема)."""

    class DataType(models.TextChoices):
        STRING = "string", "Строка"
        INT = "int", "Целое"
        DECIMAL = "decimal", "Дробное"
        DATE = "date", "Дата"
        BOOL = "bool", "Булево"
        ENUM = "enum", "Справочник значений"
        REGEX = "regex", "Regex"
        LAT = "lat", "Широта"
        LON = "lon", "Долгота"
        EMAIL = "email", "Email"
        PHONE = "phone", "Телефон"
        FK = "fk", "Ссылка на другой справочник"

    catalog = models.ForeignKey(Catalog, on_delete=models.CASCADE, related_name="columns")
    code = models.SlugField(max_length=100)          # ключ в JSONB
    name = models.CharField(max_length=255)
    data_type = models.CharField(max_length=20, choices=DataType.choices)
    is_required = models.BooleanField(default=False)
    is_key = models.BooleanField(default=False)       # бизнес-ключ для upsert (3.13)
    order = models.PositiveSmallIntegerField(default=0)

    # Настройки для конкретных типов
    regex_pattern = models.CharField(max_length=500, blank=True)
    enum_values = models.JSONField(default=list, blank=True)  # для ENUM
    fk_catalog = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="fk_columns",
    )  # для FK на другой справочник

    class Meta:
        ordering = ["order"]
        unique_together = [("catalog", "code")]

    def __str__(self):
        return f"{self.catalog.code}.{self.code}"




class CatalogRow(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "Новая (из DWH)"
        INCOMPLETE = "incomplete", "Не заполнена"
        COMPLETE = "complete", "Заполнена"
        TO_DELETE = "to_delete", "На удаление"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    catalog = models.ForeignKey(Catalog, on_delete=models.CASCADE, related_name="rows")

    # Составной бизнес-ключ
    key_data = models.JSONField(default=dict)   # {"code": "001", "date": "2024-01-01"}
    key_hash = models.CharField(max_length=64, db_index=True)  # sha256 от key_data

    data = models.JSONField(default=dict)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("catalog", "key_hash")]
        indexes = [
            models.Index(fields=["catalog", "status"]),
            models.Index(fields=["catalog", "updated_at"]),
        ]

    def save(self, *args, **kwargs):
        self.key_hash = self.compute_key_hash()
        super().save(*args, **kwargs)

    def compute_key_hash(self) -> str:
        # Стабильная сериализация: сортируем ключи, убираем пробелы
        payload = json.dumps(self.key_data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @classmethod
    def build_key_data(cls, catalog, data: dict) -> dict:
        """Собирает key_data из полного набора data по колонкам с is_key=True."""
        key_codes = list(catalog.columns.filter(is_key=True).values_list("code", flat=True))
        return {code: data.get(code) for code in key_codes}


class CatalogRowComment(models.Model):
    """Комментарий к правке строки (3.9)."""

    row = models.ForeignKey(CatalogRow, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    comment = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


class AuditLog(models.Model):
    """Аудит действий (3.21)."""

    class Action(models.TextChoices):
        CREATE = "create", "Создание"
        UPDATE = "update", "Изменение"
        DELETE = "delete", "Удаление"
        IMPORT = "import", "Импорт Excel"
        API_SYNC = "api_sync", "Синхронизация API"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=20, choices=Action.choices)
    catalog = models.ForeignKey(Catalog, null=True, on_delete=models.SET_NULL)
    object_type = models.CharField(max_length=100)   # имя таблицы (3.9)
    object_id = models.CharField(max_length=100)
    changes = models.JSONField(default=dict)          # before/after
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

class ImportJob(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "В очереди"
        RUNNING = "running", "Выполняется"
        DONE = "done", "Завершён"
        FAILED = "failed", "Ошибка"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    catalog = models.ForeignKey(Catalog, on_delete=models.CASCADE, related_name="import_jobs")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    file = models.FileField(upload_to="imports/%Y/%m/")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    total_rows = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    unchanged_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    warnings = models.JSONField(default=list)
    errors = models.JSONField(default=list)
    error_file = models.FileField(upload_to="imports/errors/%Y/%m/", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    @property
    def error_summary(self) -> str:
        """Короткое сообщение об ошибке импорта для страницы статуса."""
        if not self.errors:
            return ""
        first = self.errors[0]
        if isinstance(first, dict):
            details = first.get("errors")
            if isinstance(details, dict) and details.get("__all__"):
                return str(details["__all__"])
        return str(first)

    class Meta:
        ordering = ["-created_at"]
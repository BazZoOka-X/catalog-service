import uuid
from django.conf import settings
from django.contrib.postgres.fields import JSONField
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone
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
    code = models.SlugField(
        max_length=100, unique=True, verbose_name="Код",
        help_text="Уникальный код для API/Airflow (латиницей, без пробелов).",
    )
    name = models.CharField(max_length=255, verbose_name="Название")
    description = models.TextField(blank=True, verbose_name="Описание")
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT, verbose_name="Статус",
    )

    # Настройки оповещений (3.20)
    notification_email = models.EmailField(
        blank=True, verbose_name="Email для оповещений",
        help_text="Куда отправлять письма о зависших незаполненных строках.",
    )
    notification_bitrix_webhook = models.URLField(
        blank=True, verbose_name="Bitrix webhook",
        help_text="Webhook справочника для создания задач в Битрикс24 (необязательно).",
    )
    bitrix_responsible_id = models.BigIntegerField(
        null=True, blank=True, verbose_name="ID ответственного (Bitrix)",
        help_text="ID пользователя в Битрикс24, которому назначается задача.",
    )
    stale_days = models.PositiveSmallIntegerField(
        default=2, verbose_name="Дней без изменений",
        help_text="Через сколько дней незаполненная строка считается «зависшей».",
    )

    # Редакторы справочника (могут править строки без staff-прав)
    editors = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="editable_catalogs",
        verbose_name="Редакторы",
        help_text="Пользователи, которым разрешено редактировать этот справочник.",
    )

    # Настройки блокировки редактирования (3.15)
    edit_block_start = models.TimeField(
        null=True, blank=True, verbose_name="Блокировка с",
        help_text="Начало окна, когда редактирование запрещено (например, 08:00).",
    )
    edit_block_end = models.TimeField(
        null=True, blank=True, verbose_name="Блокировка до",
        help_text="Конец окна блокировки редактирования (например, 09:00).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def can_user_edit(self, user) -> bool:
        """Может ли пользователь редактировать этот справочник."""
        if not user or not user.is_authenticated:
            return False
        if user.is_staff or user.is_superuser:
            return True
        if self.is_edit_blocked():
            return False
        return self.editors.filter(pk=user.pk).exists()

    def is_edit_blocked(self, dt=None) -> bool:
        """Окно, в котором редактирование запрещено (для редакторов, не для админов)."""
        if not (self.edit_block_start and self.edit_block_end):
            return False
        now = (dt or timezone.localtime()).time()
        start, end = self.edit_block_start, self.edit_block_end
        if start <= end:
            return start <= now <= end
        # окно переходит через полночь (например, 22:00–06:00)
        return now >= start or now <= end


class CatalogColumn(models.Model):
    """Описание колонки справочника (схема)."""

    class DataType(models.TextChoices):
        STRING = "string", "Строка"
        INT = "int", "Целое"
        DECIMAL = "decimal", "Дробное"
        DATE = "date", "Дата"
        BOOL = "bool", "Булево"
        ENUM = "enum", "Справочник значений"
        LIST = "list", "Список"
        REGEX = "regex", "Regex"
        LAT = "lat", "Широта"
        LON = "lon", "Долгота"
        EMAIL = "email", "Email"
        PHONE = "phone", "Телефон"
        FK = "fk", "Ссылка на другой справочник"

    catalog = models.ForeignKey(Catalog, on_delete=models.CASCADE, related_name="columns")
    code = models.SlugField(
        max_length=100, verbose_name="Код",
        help_text="Ключ колонки в данных (латиницей, без пробелов).",
    )
    name = models.CharField(
        max_length=255, verbose_name="Название",
        help_text="Заголовок колонки в Excel — импорт сопоставляет по нему.",
    )
    data_type = models.CharField(
        max_length=20, choices=DataType.choices, verbose_name="Тип данных",
    )
    is_required = models.BooleanField(
        default=False, verbose_name="Обязательное",
        help_text="Если включено — строка без этого значения считается «не заполненной».",
    )
    is_key = models.BooleanField(
        default=False, verbose_name="Бизнес-ключ",
        help_text="По этим колонкам определяется уникальность строки (для обновления при импорте).",
    )
    order = models.PositiveSmallIntegerField(default=0, verbose_name="Порядок")

    # Настройки для конкретных типов
    regex_pattern = models.CharField(
        max_length=500, blank=True, verbose_name="Regex-шаблон",
        help_text="Регулярное выражение для типа «regex».",
    )
    enum_values = models.JSONField(
        default=list, blank=True, verbose_name="Список значений (enum)",
        help_text='Для типа «enum»: список вида [{"code": "active", "label": "Активен"}, ...].',
        encoder=DjangoJSONEncoder,
    )
    help_text = models.CharField(
        max_length=500, blank=True, default="",
        verbose_name="Подсказка к колонке (tooltip)",
        help_text="Текст-подсказка, показывается в заголовке колонки при наведении.",
    )
    fk_column = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="referenced_by", verbose_name="Колонка другого справочника",
        help_text="Колонка целевого справочника, значения которой доступны для выбора (обычно бизнес-ключ).",
    )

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
    key_data = models.JSONField(default=dict, encoder=DjangoJSONEncoder)   # {"code": "001", "date": "2024-01-01"}
    key_hash = models.CharField(max_length=64, db_index=True)  # sha256 от key_data

    data = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # В пределах активного набора строк справочника бизнес-ключ уникален
            # (мягко удалённые не мешают — их воскрешает повторный импорт/upsert).
            models.UniqueConstraint(
                fields=["catalog", "key_hash"],
                condition=models.Q(deleted_at__isnull=True),
                name="uq_catalogrow_catalog_key_active",
            ),
        ]
        indexes = [
            models.Index(fields=["catalog", "status"]),
            models.Index(fields=["catalog", "updated_at"]),
        ]

    def save(self, *args, **kwargs):
        self.key_hash = self.compute_key_hash()
        super().save(*args, **kwargs)

    def compute_key_hash(self) -> str:
        # Стабильная сериализация: сортируем ключи, убираем пробелы
        payload = json.dumps(self.key_data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), cls=DjangoJSONEncoder)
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
    changes = models.JSONField(default=dict, encoder=DjangoJSONEncoder)          # before/after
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
    full_replace = models.BooleanField(default=False)  # заменить справочник полностью
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    total_rows = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    unchanged_count = models.PositiveIntegerField(default=0)
    deleted_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    warnings = models.JSONField(default=list, encoder=DjangoJSONEncoder)
    errors = models.JSONField(default=list, encoder=DjangoJSONEncoder)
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
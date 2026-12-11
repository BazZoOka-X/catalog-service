from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from ninja import NinjaAPI, Schema
from ninja.errors import HttpError
from ninja.security import HttpBearer
from ninja.throttling import AuthRateThrottle, UserRateThrottle

from .models import AuditLog, Catalog, CatalogRow
from .services.keys import build_key_data, compute_key_hash
from .services.validation import validate_key_fields, validate_row
from django.contrib.auth.decorators import login_required  
from django.contrib.auth.models import AnonymousUser
from .models import AuditLog, Catalog, CatalogRow, CatalogRowComment
from .services.validation import VALIDATORS, validate_row

api = NinjaAPI(title="Catalog Service API", version="0.1.0")

logger = logging.getLogger(__name__)


@api.exception_handler(Exception)
def on_unhandled_exception(request, exc):
    """Возвращает JSON вместо HTML-500, чтобы фронт показал читаемую ошибку."""
    logger.exception("Unhandled API error")
    return api.create_response(
        request,
        {"detail": f"{exc.__class__.__name__}: {exc}"},
        status=500,
    )


# ---------- Auth ----------

class AirflowTokenAuth(HttpBearer):
    def authenticate(self, request, token):
        if token == settings.AIRFLOW_API_TOKEN:
            return token
        return None


airflow_auth = AirflowTokenAuth()


# ---------- Schemas ----------

class RowOut(Schema):
    external_id: str
    key_data: dict[str, Any]
    data: dict[str, Any]
    status: str
    updated_at: datetime


class SnapshotOut(Schema):
    catalog: str
    count: int
    rows: list[RowOut]


class UpsertRowIn(Schema):
    data: dict[str, Any]


class UpsertIn(Schema):
    rows: list[UpsertRowIn]


class UpsertError(Schema):
    index: int
    key_data: dict[str, Any]
    errors: dict[str, str]


class UpsertOut(Schema):
    catalog: str
    created: int
    updated: int
    unchanged: int
    errors: list[UpsertError]


# ---------- Helpers ----------

def _get_catalog(code: str) -> Catalog:
    catalog = Catalog.objects.filter(code=code, status=Catalog.Status.ACTIVE).first()
    if not catalog:
        raise HttpError(404, f"Справочник '{code}' не найден или не активен")
    return catalog


# ---------- Endpoints ----------

def _timed(fn, timeout=2):
    """Выполнить fn с таймаутом, чтобы health не зависал при недоступных зависимостях."""
    import threading
    result = {}

    def run():
        try:
            result["value"] = fn()
        except Exception as exc:
            result["value"] = f"error: {exc.__class__.__name__}"

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    return result.get("value", "timeout")


@api.get("/health")
def health(request):
    """Статус сервиса и его зависимостей: БД, Redis, Celery."""
    from django.db import connection

    def check_db():
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return "ok"

    def check_redis():
        import redis as redis_lib
        r = redis_lib.Redis.from_url(
            settings.CELERY_BROKER_URL, socket_connect_timeout=2, socket_timeout=2,
        )
        r.ping()
        return "ok"

    def check_celery():
        from config.celery import app as celery_app
        pong = celery_app.control.ping(timeout=1)
        return "ok" if pong else "no-workers"

    checks = {
        "database": _timed(check_db),
        "redis": _timed(check_redis),
        "celery": _timed(check_celery),
    }

    overall = "ok" if all(v == "ok" for v in checks.values()) else "degraded"
    return {"status": overall, **checks}


@api.get("/catalogs/{code}/rows/", response=SnapshotOut, auth=airflow_auth, throttle=[AuthRateThrottle()])
def get_rows(request, code: str, updated_since: datetime | None = None):
    """Full snapshot строк справочника для выгрузки в DWH."""
    catalog = _get_catalog(code)

    qs = CatalogRow.objects.filter(catalog=catalog, deleted_at__isnull=True)
    if updated_since:
        qs = qs.filter(updated_at__gte=updated_since)

    rows = [
        RowOut(
            external_id=compute_key_hash(row.key_data),
            key_data=row.key_data,
            data=row.data,
            status=row.status,
            updated_at=row.updated_at,
        )
        for row in qs
    ]
    return SnapshotOut(catalog=catalog.code, count=len(rows), rows=rows)


@api.post("/catalogs/{code}/upsert/", response=UpsertOut, auth=airflow_auth, throttle=[AuthRateThrottle()])
def upsert_rows(request, code: str, payload: UpsertIn):
    """Upsert строк из Airflow/DBT. Ключевые поля обязательны (strict_keys)."""
    catalog = _get_catalog(code)

    created = updated = unchanged = 0
    errors: list[UpsertError] = []

    # Предзагрузка колонок и ключевых кодов — 1 запрос вместо N
    columns = list(catalog.columns.all())
    key_codes = [c.code for c in columns if c.is_key]

    for idx, item in enumerate(payload.rows):
        # 1. Строгая проверка ключей
        key_errors = validate_key_fields(catalog, item.data)
        if key_errors:
            errors.append(UpsertError(
                index=idx,
                key_data={c: item.data.get(c) for c in key_codes},
                errors=key_errors,
            ))
            continue

        # 2. Полная валидация с strict_keys=True
        result = validate_row(catalog, item.data, strict_keys=True, allow_missing_required=True)
        if not result.valid:
            errors.append(UpsertError(
                index=idx,
                key_data={c: item.data.get(c) for c in key_codes},
                errors=result.errors,
            ))
            continue

        # 3. Сборка ключа и upsert
        key_data = build_key_data(catalog, result.cleaned)
        key_hash = compute_key_hash(key_data)

        # Определяем статус: если все обязательные поля заполнены — complete, иначе incomplete
        required_missing = any(
            result.cleaned.get(c.code) in (None, "")
            for c in columns if c.is_required
        )
        status = CatalogRow.Status.INCOMPLETE if required_missing else CatalogRow.Status.COMPLETE

        with transaction.atomic():
            obj, was_created = CatalogRow.objects.select_for_update().get_or_create(
                catalog=catalog,
                key_hash=key_hash,
                defaults={
                    "key_data": key_data,
                    "data": result.cleaned,
                    "status": status,
                },
            )
            if was_created:
                created += 1
            else:
                changed = False
                # «Воскрешаем» мягко удалённую строку и поднимаем её актуальными данными.
                if obj.deleted_at is not None:
                    obj.deleted_at = None
                    changed = True
                if obj.data != result.cleaned:
                    obj.data = result.cleaned
                    changed = True
                if obj.status != status:
                    obj.status = status
                    changed = True
                if changed:
                    obj.save(update_fields=["data", "status", "deleted_at", "updated_at"])
                    updated += 1
                else:
                    unchanged += 1

            AuditLog.objects.create(
                user=None,
                action=AuditLog.Action.API_SYNC if was_created else AuditLog.Action.UPDATE,
                catalog=catalog,
                object_type="CatalogRow",
                object_id=str(obj.id),
                changes={"created": was_created},
            )

    return UpsertOut(
        catalog=catalog.code,
        created=created,
        updated=updated,
        unchanged=unchanged,
        errors=errors,
    )

class RowPatchIn(Schema):
    column_code: str
    value: Any
    comment: str = ""


class RowPatchOut(Schema):
    id: str
    status: str
    status_display: str
    value: Any
    updated_at: datetime
    error: str | None = None


class RowCreateIn(Schema):
    data: dict[str, Any]
    comment: str = ""


class RowOutFull(Schema):
    id: str
    status: str
    status_display: str
    data: dict[str, Any]
    updated_at: datetime


class RowDeleteIn(Schema):
    comment: str = ""


def _require_editor(request, catalog: Catalog):
    if not catalog.can_user_edit(request.user):
        if catalog.is_edit_blocked():
            raise HttpError(403, "Редактирование временно заблокировано")
        raise HttpError(403, "Требуются права редактора")


def _recalc_status(catalog: Catalog, data: dict) -> str:
    missing = any(
        data.get(c.code) in (None, "")
        for c in catalog.columns.filter(is_required=True)
    )
    return CatalogRow.Status.INCOMPLETE if missing else CatalogRow.Status.COMPLETE


@api.patch("/rows/{row_id}/", response=RowPatchOut, throttle=[UserRateThrottle()])
def patch_row(request, row_id: str, payload: RowPatchIn):
    row = CatalogRow.objects.select_related("catalog").filter(pk=row_id).first()
    if not row:
        raise HttpError(404, "Строка не найдена")

    catalog = row.catalog
    _require_editor(request, catalog)
    column = catalog.columns.filter(code=payload.column_code).first()
    if not column:
        raise HttpError(400, f"Колонка '{payload.column_code}' не найдена в справочнике")
    if column.is_key:
        raise HttpError(400, f"Поле '{column.code}' является ключевым и не редактируется")

    # Валидируем только изменяемое поле
    validator = VALIDATORS.get(column.data_type)
    if validator is None:
        raise HttpError(400, f"Неизвестный тип данных: {column.data_type}")

    
    if payload.value in (None, ""):
        if column.is_required:
            return RowPatchOut(
                id=str(row.id), status=row.status,
                status_display=row.get_status_display(),
                value=None, updated_at=row.updated_at,
                error="Обязательное поле не заполнено",
            )
        cleaned = None
    else:
        try:
            cleaned = validator(payload.value, column)
        except ValueError as e:
            return RowPatchOut(
                id=str(row.id), status=row.status,
                status_display=row.get_status_display(),
                value=None, updated_at=row.updated_at,
                error=str(e),
            )

    old_value = row.data.get(column.code)
    new_data = {**row.data, column.code: cleaned}
    new_status = _recalc_status(catalog, new_data)

    with transaction.atomic():
        row.data = new_data
        row.status = new_status
        row.save(update_fields=["data", "status", "updated_at"])

        AuditLog.objects.create(
            user=request.user,
            action=AuditLog.Action.UPDATE,
            catalog=catalog,
            object_type="CatalogRow",
            object_id=str(row.id),
            changes={"before": {column.code: old_value}, "after": {column.code: cleaned}},
            comment=payload.comment,
        )
        if payload.comment:
            CatalogRowComment.objects.create(
                row=row, author=request.user, comment=payload.comment,
            )

    return RowPatchOut(
        id=str(row.id), status=row.status,
        status_display=row.get_status_display(),
        value=cleaned, updated_at=row.updated_at, error=None,
    )


@api.post("/catalogs/{code}/rows/", response=RowOutFull, throttle=[UserRateThrottle()])
def create_row(request, code: str, payload: RowCreateIn):
    catalog = Catalog.objects.filter(code=code, status=Catalog.Status.ACTIVE).first()
    if not catalog:
        raise HttpError(404, "Справочник не найден")

    _require_editor(request, catalog)

    result = validate_row(catalog, payload.data, strict_keys=True, allow_missing_required=True)
    if not result.valid:
        raise HttpError(400, str(result.errors))

    key_data = build_key_data(catalog, result.cleaned)
    key_hash = compute_key_hash(key_data)

    if CatalogRow.objects.filter(catalog=catalog, key_hash=key_hash).exists():
        raise HttpError(409, "Строка с таким ключом уже существует")

    status = _recalc_status(catalog, result.cleaned)

    with transaction.atomic():
        row = CatalogRow.objects.create(
            catalog=catalog, key_data=key_data, key_hash=key_hash,
            data=result.cleaned, status=status,
        )
        AuditLog.objects.create(
            user=request.user, action=AuditLog.Action.CREATE,
            catalog=catalog, object_type="CatalogRow", object_id=str(row.id),
            changes={"data": result.cleaned}, comment=payload.comment,
        )

    return RowOutFull(
        id=str(row.id), status=row.status, status_display=row.get_status_display(),
        data=row.data, updated_at=row.updated_at,
    )


@api.post("/rows/{row_id}/delete/", throttle=[UserRateThrottle()])
def delete_row(request, row_id: str, payload: RowDeleteIn):
    row = CatalogRow.objects.select_related("catalog").filter(pk=row_id).first()
    if not row:
        raise HttpError(404, "Строка не найдена")

    _require_editor(request, row.catalog)

    from django.utils import timezone

    with transaction.atomic():
        row.deleted_at = timezone.now()
        row.status = CatalogRow.Status.TO_DELETE
        row.save(update_fields=["deleted_at", "status", "updated_at"])
        AuditLog.objects.create(
            user=request.user, action=AuditLog.Action.DELETE,
            catalog=row.catalog, object_type="CatalogRow", object_id=str(row.id),
            changes={}, comment=payload.comment,
        )

    return {"status": "ok"}


@api.post("/rows/{row_id}/restore/", throttle=[UserRateThrottle()])
def restore_row(request, row_id: str, payload: RowDeleteIn):
    row = CatalogRow.objects.select_related("catalog").filter(pk=row_id).first()
    if not row:
        raise HttpError(404, "Строка не найдена")

    _require_editor(request, row.catalog)

    with transaction.atomic():
        row.deleted_at = None
        row.status = _recalc_status(row.catalog, row.data)
        row.save(update_fields=["deleted_at", "status", "updated_at"])
        AuditLog.objects.create(
            user=request.user, action=AuditLog.Action.UPDATE,
            catalog=row.catalog, object_type="CatalogRow", object_id=str(row.id),
            changes={"restored": True}, comment=payload.comment,
        )

    return {"status": "ok"}
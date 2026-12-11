"""Импорт строк справочника из Excel."""
from __future__ import annotations

import io
import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from django.core.files.base import ContentFile
from openpyxl import Workbook, load_workbook

from catalogs.models import Catalog, CatalogRow, ImportJob
from catalogs.services.keys import build_key_data, compute_key_hash
from catalogs.services.validation import validate_key_fields, validate_row

logger = logging.getLogger(__name__)


@dataclass
class ImportResult:
    total: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0
    errors: list[dict] = field(default_factory=list)   # [{"row": 5, "data": {...}, "errors": {...}}]
    warnings: list[dict] = field(default_factory=list) # [{"row": 1, "message": "..."}]


def _normalize_header(value: Any) -> str:
    return str(value).strip().lower() if value is not None else ""


def _build_column_map(catalog: Catalog, headers: list[str]) -> tuple[dict[int, str], list[dict]]:
    """Сопоставляет индексы колонок Excel с code колонок справочника.

    Возвращает (mapping, warnings). Сопоставление — сначала по названию (name),
    затем по коду (code), регистронезависимо.
    """
    warnings: list[dict] = []
    columns = list(catalog.columns.all())
    by_name = {_normalize_header(c.name): c.code for c in columns}
    by_code = {_normalize_header(c.code): c.code for c in columns}
    mapping: dict[int, str] = {}

    for idx, header in enumerate(headers):
        norm = _normalize_header(header)
        if not norm:
            continue
        code = by_name.get(norm) or by_code.get(norm)
        if code is None:
            available = ", ".join(sorted({c.name for c in columns if c.name}))
            warnings.append({
                "row": 1,
                "message": (
                    f"Колонка '{header}' не найдена в схеме справочника — пропущена. "
                    f"Доступные названия: {available}"
                ),
            })
            continue
        mapping[idx] = code

    return mapping, warnings


def parse_excel(file_obj, catalog: Catalog) -> tuple[list[dict], list[dict]]:
    """Читает Excel и возвращает (rows, warnings). Каждая row — dict {code: value}."""
    wb = load_workbook(file_obj, read_only=True, data_only=True)
    ws = wb.active

    iterator = ws.iter_rows(values_only=True)
    try:
        headers = list(next(iterator))
    except StopIteration:
        return [], [{"row": 1, "message": "Файл пуст"}]

    mapping, warnings = _build_column_map(catalog, headers)
    if not mapping:
        return [], warnings + [{"row": 1, "message": "Ни одна колонка не сопоставлена со схемой"}]

    rows: list[dict] = []
    for row_idx, values in enumerate(iterator, start=2):
        if all(v is None or str(v).strip() == "" for v in values):
            continue  # пустая строка
        data = {code: values[idx] if idx < len(values) else None for idx, code in mapping.items()}
        rows.append({"row_number": row_idx, "data": data})

    return rows, warnings


def _set_status(cleaned: dict, catalog: Catalog) -> str:
    missing = any(
        cleaned.get(c.code) in (None, "")
        for c in catalog.columns.filter(is_required=True)
    )
    return CatalogRow.Status.INCOMPLETE if missing else CatalogRow.Status.COMPLETE


def import_rows(catalog: Catalog, rows: list[dict], *, full_replace: bool = False) -> ImportResult:
    """Валидирует и upsert'ит строки. Ошибки собираются, не прерывая импорт.

    full_replace=True — после импорта мягко удаляются строки, которых нет в файле.
    """
    from django.utils import timezone

    result = ImportResult(total=len(rows))
    columns = list(catalog.columns.all())
    imported_keys: set[str] = set()
    key_counts: Counter = Counter()

    for item in rows:
        row_number = item["row_number"]
        data = item["data"]

        key_errors = validate_key_fields(catalog, data)
        if key_errors:
            result.errors.append({"row": row_number, "data": data, "errors": key_errors})
            continue

        validation = validate_row(catalog, data, strict_keys=True, allow_missing_required=True)
        if not validation.valid:
            result.errors.append({"row": row_number, "data": data, "errors": validation.errors})
            continue

        key_data = build_key_data(catalog, validation.cleaned)
        key_hash = compute_key_hash(key_data)
        imported_keys.add(key_hash)
        key_counts[key_hash] += 1
        status = _set_status(validation.cleaned, catalog)

        obj, was_created = CatalogRow.objects.get_or_create(
            catalog=catalog,
            key_hash=key_hash,
            defaults={"key_data": key_data, "data": validation.cleaned, "status": status},
        )
        if was_created:
            result.created += 1
        else:
            changed = False
            # «Воскрешаем» мягко удалённую строку и поднимаем её актуальными данными.
            if obj.deleted_at is not None:
                obj.deleted_at = None
                changed = True
            if obj.data != validation.cleaned:
                obj.data = validation.cleaned
                changed = True
            if obj.status != status:
                obj.status = status
                changed = True
            if changed:
                obj.save(update_fields=["data", "status", "deleted_at", "updated_at"])
                result.updated += 1
            else:
                result.unchanged += 1

    # Предупреждаем о дублях бизнес-ключа в файле (они схлопываются в одну строку).
    dup_keys = [k for k, c in key_counts.items() if c > 1]
    if dup_keys:
        collapsed = sum(key_counts[k] - 1 for k in dup_keys)
        result.warnings.append({
            "row": 1,
            "message": (
                f"В файле {len(dup_keys)} дублей бизнес-ключа: {collapsed} строк схлопнутся. "
                "Проверьте уникальность значений ключевой колонки."
            ),
        })

    # Полная замена: удаляем то, чего нет в файле (только если импорт прошёл без ошибок
    # и в файле были строки — иначе можно случайно очистить справочник).
    if full_replace and imported_keys and not result.errors:
        to_delete = catalog.rows.filter(deleted_at__isnull=True).exclude(key_hash__in=imported_keys)
        result.deleted = to_delete.count()
        to_delete.update(deleted_at=timezone.now(), status=CatalogRow.Status.TO_DELETE)

    return result


def build_error_file(catalog: Catalog, errors: list[dict]) -> bytes:
    """Генерирует Excel с ошибочными строками и колонкой errors."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Ошибки"

    columns = list(catalog.columns.all())
    header = ["row_number"] + [c.name for c in columns] + ["errors"]
    ws.append(header)

    for err in errors:
        data = err["data"]
        row = [err["row"]]
        row.extend(data.get(c.code) for c in columns)
        row.append("; ".join(f"{k}: {v}" for k, v in err["errors"].items()))
        ws.append(row)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def run_import_job(job_id: str) -> None:
    """Выполняет импорт по ImportJob. Вызывается из Celery или синхронно."""
    from django.utils import timezone

    job = ImportJob.objects.select_related("catalog", "user").get(pk=job_id)
    job.status = ImportJob.Status.RUNNING
    job.save(update_fields=["status"])

    try:
        job.file.open("rb")
        rows, warnings = parse_excel(job.file, job.catalog)
        job.file.close()

        if len(rows) > 50000:  # safety, дублирует проверку на вьюхе
            raise ValueError(f"Слишком много строк: {len(rows)}")

        result = import_rows(job.catalog, rows, full_replace=job.full_replace)

        job.total_rows = result.total
        job.created_count = result.created
        job.updated_count = result.updated
        job.unchanged_count = result.unchanged
        job.deleted_count = result.deleted
        job.error_count = len(result.errors)
        job.warnings = warnings + result.warnings
        job.errors = [
            {"row": e["row"], "errors": e["errors"]}
            for e in result.errors
        ]

        if result.errors:
            content = build_error_file(job.catalog, result.errors)
            job.error_file.save(f"errors_{job.id}.xlsx", ContentFile(content), save=False)

        job.status = ImportJob.Status.DONE
        job.finished_at = timezone.now()
        job.save()

        logger.info(
            "ImportJob %s done: total=%s created=%s updated=%s unchanged=%s errors=%s",
            job.id, result.total, result.created, result.updated, result.unchanged, len(result.errors),
        )
    except Exception as exc:
        logger.exception("ImportJob %s failed", job_id)
        job.status = ImportJob.Status.FAILED
        job.errors = [{"row": 0, "errors": {"__all__": str(exc)}}]
        job.finished_at = timezone.now()
        job.save()
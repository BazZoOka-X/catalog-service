"""Валидация данных строк справочника по схеме CatalogColumn."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import phonenumbers
from email_validator import EmailNotValidError, validate_email


@dataclass
class ValidationResult:
    valid: bool
    errors: dict[str, str] = field(default_factory=dict)   # {column_code: message}
    cleaned: dict[str, Any] = field(default_factory=dict)  # приведённые значения


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _validate_string(value: Any, column) -> Any:
    if not isinstance(value, str):
        raise ValueError("ожидается строка")
    return value.strip()


def _validate_int(value: Any, column) -> int:
    if isinstance(value, bool):  # bool — подкласс int, отсекаем
        raise ValueError("ожидается целое число")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        s = value.strip().replace(" ", "")
        if not re.fullmatch(r"-?\d+", s):
            raise ValueError("ожидается целое число")
        return int(s)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raise ValueError("ожидается целое число")


def _validate_decimal(value: Any, column) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("ожидается число")
    try:
        if isinstance(value, str):
            value = value.strip().replace(" ", "").replace(",", ".")
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("ожидается число")


def _validate_bool(value: Any, column) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("true", "1", "yes", "y", "да", "истина"):
            return True
        if s in ("false", "0", "no", "n", "нет", "ложь"):
            return False
    raise ValueError("ожидается булево значение (true/false)")


def _validate_date(value: Any, column) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        s = value.strip()
        for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                continue
    raise ValueError("ожидается дата в формате YYYY-MM-DD")


def _validate_enum(value: Any, column) -> str:
    if not isinstance(value, str):
        raise ValueError("ожидается строковый код из списка")
    allowed = {item["code"] for item in (column.enum_values or []) if isinstance(item, dict) and "code" in item}
    if value not in allowed:
        raise ValueError(f"значение должно быть одним из: {', '.join(sorted(allowed))}")
    return value


def _validate_regex(value: Any, column) -> str:
    if not isinstance(value, str):
        raise ValueError("ожидается строка")
    pattern = column.regex_pattern
    if not pattern:
        return value
    if not re.fullmatch(pattern, value):
        raise ValueError(f"значение не соответствует шаблону {pattern}")
    return value


def _validate_lat(value: Any, column) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        raise ValueError("ожидается число (широта)")
    if not -90 <= f <= 90:
        raise ValueError("широта должна быть в диапазоне -90..90")
    return f


def _validate_lon(value: Any, column) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        raise ValueError("ожидается число (долгота)")
    if not -180 <= f <= 180:
        raise ValueError("долгота должна быть в диапазоне -180..180")
    return f


def _validate_email(value: Any, column) -> str:
    if not isinstance(value, str):
        raise ValueError("ожидается email")
    try:
        result = validate_email(value.strip(), check_deliverability=False)
        return result.normalized
    except EmailNotValidError as e:
        raise ValueError(f"некорректный email: {e}")


def _validate_phone(value: Any, column) -> str:
    if not isinstance(value, str):
        raise ValueError("ожидается телефон в формате E.164 (+79991234567)")
    s = value.strip()
    if not s.startswith("+"):
        raise ValueError("телефон должен начинаться с '+' (E.164)")
    try:
        parsed = phonenumbers.parse(s, None)
    except phonenumbers.NumberParseException:
        raise ValueError("некорректный телефон")
    if not phonenumbers.is_valid_number(parsed):
        raise ValueError("некорректный или несуществующий номер")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def _validate_fk(value: Any, column) -> Any:
    """Проверка ссылки: значение должно существовать в целевой колонке справочника."""
    if not isinstance(value, str):
        raise ValueError("ожидается бизнес-ключ целевой записи")
    value = value.strip()
    if not value:
        raise ValueError("бизнес-ключ не заполнен")
    target_col = column.fk_column
    if target_col is not None:
        exists = target_col.catalog.rows.filter(
            deleted_at__isnull=True,
            **{f"data__{target_col.code}": value},
        ).exists()
        if not exists:
            raise ValueError(f"значение '{value}' не найдено в справочнике '{target_col.catalog.name}'")
    return value


def _validate_list(value: Any, column) -> list:
    """Список значений: принимает list/tuple или строку (JSON-массив или через запятую)."""
    if isinstance(value, (list, tuple)):
        items = list(value)
    elif isinstance(value, str):
        s = value.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                parsed = json.loads(s)
            except ValueError:
                raise ValueError("ожидается список (JSON-массив или значения через запятую)")
            if not isinstance(parsed, list):
                raise ValueError("ожидается список (JSON-массив или значения через запятую)")
            items = parsed
        else:
            items = [x.strip() for x in s.split(",") if x.strip()]
    else:
        raise ValueError("ожидается список (значения через запятую)")
    return [str(x) for x in items]


VALIDATORS = {
    "string": _validate_string,
    "int": _validate_int,
    "decimal": _validate_decimal,
    "bool": _validate_bool,
    "date": _validate_date,
    "enum": _validate_enum,
    "list": _validate_list,
    "regex": _validate_regex,
    "lat": _validate_lat,
    "lon": _validate_lon,
    "email": _validate_email,
    "phone": _validate_phone,
    "fk": _validate_fk,
}


def validate_row(catalog, data: dict, *, strict_keys: bool = False, allow_missing_required: bool = False) -> ValidationResult:
    """Валидирует data по колонкам справочника.

    strict_keys=True — все колонки с is_key=True обязательны (для upsert).
    allow_missing_required=True — обязательные (is_required) колонки можно оставить
    пустыми: строка не отклоняется, а помечается «не заполнена».
    """
    errors: dict[str, str] = {}
    cleaned: dict[str, Any] = {}

    for column in catalog.columns.all():
        raw = data.get(column.code)
        required = (column.is_required and not allow_missing_required) or (strict_keys and column.is_key)

        if _is_empty(raw):
            if required:
                errors[column.code] = "обязательное поле не заполнено"
            cleaned[column.code] = None
            continue

        validator = VALIDATORS.get(column.data_type)
        if validator is None:
            errors[column.code] = f"неизвестный тип данных: {column.data_type}"
            continue

        try:
            cleaned[column.code] = validator(raw, column)
        except ValueError as e:
            errors[column.code] = str(e)

    return ValidationResult(valid=not errors, errors=errors, cleaned=cleaned)


def validate_key_fields(catalog, data: dict) -> dict[str, str]:
    """Отдельная проверка ключевых полей (для upsert из Airflow)."""
    errors: dict[str, str] = {}
    for column in catalog.columns.filter(is_key=True):
        raw = data.get(column.code)
        if _is_empty(raw):
            errors[column.code] = "ключевое поле не заполнено"
    return errors
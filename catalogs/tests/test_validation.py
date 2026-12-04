from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from catalogs.services.validation import validate_key_fields, validate_row


def make_column(code, data_type, **kwargs):
    col = MagicMock()
    col.code = code
    col.data_type = data_type
    col.is_required = kwargs.get("is_required", False)
    col.is_key = kwargs.get("is_key", False)
    col.regex_pattern = kwargs.get("regex_pattern", "")
    col.enum_values = kwargs.get("enum_values", [])
    return col


def make_catalog(columns):
    catalog = MagicMock()
    catalog.columns.all.return_value = columns
    catalog.columns.filter.return_value = [c for c in columns if c.is_key]
    return catalog


@pytest.mark.parametrize("raw,expected", [
    (42, 42),
    (" 42 ", 42),
    ("-7", -7),
    (42.0, 42),
])
def test_int_valid(raw, expected):
    col = make_column("x", "int")
    result = validate_row(make_catalog([col]), {"x": raw})
    assert result.valid, result.errors
    assert result.cleaned["x"] == expected


@pytest.mark.parametrize("raw", ["abc", "1.5", True, None])
def test_int_invalid(raw):
    col = make_column("x", "int", is_required=True)
    result = validate_row(make_catalog([col]), {"x": raw})
    assert not result.valid


def test_decimal_comma():
    col = make_column("x", "decimal")
    result = validate_row(make_catalog([col]), {"x": "1 234,56"})
    assert result.valid
    assert result.cleaned["x"] == Decimal("1234.56")


def test_bool_variants():
    col = make_column("x", "bool")
    for raw, expected in [("да", True), ("no", False), (1, True), (0, False)]:
        result = validate_row(make_catalog([col]), {"x": raw})
        assert result.valid
        assert result.cleaned["x"] is expected


def test_date_formats():
    col = make_column("x", "date")
    for raw in ["2024-01-31", "31.01.2024", "31/01/2024"]:
        result = validate_row(make_catalog([col]), {"x": raw})
        assert result.valid
        assert result.cleaned["x"] == date(2024, 1, 31)


def test_enum():
    col = make_column(
        "status", "enum",
        enum_values=[{"code": "active", "label": "Активен"}, {"code": "blocked", "label": "Заблокирован"}],
    )
    assert validate_row(make_catalog([col]), {"status": "active"}).valid
    assert not validate_row(make_catalog([col]), {"status": "unknown"}).valid


def test_regex():
    col = make_column("inn", "regex", regex_pattern=r"\d{10}")
    assert validate_row(make_catalog([col]), {"inn": "1234567890"}).valid
    assert not validate_row(make_catalog([col]), {"inn": "12345"}).valid


def test_lat_lon():
    lat = make_column("lat", "lat")
    lon = make_column("lon", "lon")
    catalog = make_catalog([lat, lon])
    assert validate_row(catalog, {"lat": 55.75, "lon": 37.61}).valid
    assert not validate_row(catalog, {"lat": 100, "lon": 37.61}).valid
    assert not validate_row(catalog, {"lat": 55.75, "lon": 200}).valid


def test_email():
    col = make_column("email", "email")
    assert validate_row(make_catalog([col]), {"email": "user@example.com"}).valid
    assert not validate_row(make_catalog([col]), {"email": "not-an-email"}).valid


def test_phone_e164():
    col = make_column("phone", "phone")
    assert validate_row(make_catalog([col]), {"phone": "+79991234567"}).valid
    assert not validate_row(make_catalog([col]), {"phone": "89991234567"}).valid  # без +

    # Телефон с пробелами валиден и нормализуется в E.164
    result = validate_row(make_catalog([col]), {"phone": "+7 999 123 45 67"})
    assert result.valid
    assert result.cleaned["phone"] == "+79991234567"

    # А вот мусор — невалиден
    assert not validate_row(make_catalog([col]), {"phone": "+7 999 123"}).valid


def test_required():
    col = make_column("x", "string", is_required=True)
    result = validate_row(make_catalog([col]), {})
    assert not result.valid
    assert "x" in result.errors


def test_allow_missing_required():
    col = make_column("x", "string", is_required=True)
    catalog = make_catalog([col])
    # по умолчанию обязательное поле пустое — ошибка
    assert not validate_row(catalog, {}).valid
    # allow_missing_required=True — можно оставить пустым (строка будет «не заполнена»)
    result = validate_row(catalog, {}, allow_missing_required=True)
    assert result.valid
    assert result.cleaned["x"] is None


def test_strict_keys():
    key_col = make_column("code", "string", is_key=True)
    opt_col = make_column("name", "string")
    catalog = make_catalog([key_col, opt_col])

    # Без strict_keys ключ не обязателен
    assert validate_row(catalog, {"name": "foo"}).valid
    # Со strict_keys — обязателен
    result = validate_row(catalog, {"name": "foo"}, strict_keys=True)
    assert not result.valid
    assert "code" in result.errors


def test_validate_key_fields():
    key_col = make_column("code", "string", is_key=True)
    catalog = make_catalog([key_col])
    assert validate_key_fields(catalog, {"code": "A"}) == {}
    assert "code" in validate_key_fields(catalog, {})
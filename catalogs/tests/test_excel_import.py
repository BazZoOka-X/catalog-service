import io

import pytest
from openpyxl import Workbook

from catalogs.models import Catalog, CatalogColumn, CatalogRow
from catalogs.services.excel_import import build_error_file, import_rows, parse_excel


@pytest.fixture
def catalog(db):
    c = Catalog.objects.create(code="contractors", name="Контрагенты", status=Catalog.Status.ACTIVE)
    CatalogColumn.objects.create(catalog=c, code="code", name="Код", data_type="string", is_key=True, is_required=True)
    CatalogColumn.objects.create(catalog=c, code="name", name="Наименование", data_type="string", is_required=True)
    CatalogColumn.objects.create(catalog=c, code="inn", name="ИНН", data_type="regex", regex_pattern=r"\d{10}")
    return c


def _make_xlsx(headers, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_parse_excel_maps_by_name(catalog):
    buf = _make_xlsx(["Код", "Наименование", "ИНН"], [["C1", "Ромашка", "1234567890"]])
    rows, warnings = parse_excel(buf, catalog)
    assert warnings == []
    assert rows[0]["data"] == {"code": "C1", "name": "Ромашка", "inn": "1234567890"}


def test_parse_excel_unknown_column_warning(catalog):
    buf = _make_xlsx(["Код", "Наименование", "Лишняя"], [["C1", "Ромашка", "x"]])
    rows, warnings = parse_excel(buf, catalog)
    assert len(warnings) == 1
    assert "Лишняя" in warnings[0]["message"]


def test_import_rows_creates_and_reports_errors(catalog):
    rows = [
        {"row_number": 2, "data": {"code": "C1", "name": "Ромашка", "inn": "1234567890"}},
        {"row_number": 3, "data": {"code": "", "name": "Без кода"}},      # ошибка ключа
        {"row_number": 4, "data": {"code": "C4", "name": "Плохой ИНН", "inn": "123"}},  # ошибка regex
    ]
    result = import_rows(catalog, rows)
    assert result.created == 1
    assert len(result.errors) == 2
    assert CatalogRow.objects.count() == 1


def test_import_idempotent(catalog):
    rows = [{"row_number": 2, "data": {"code": "C1", "name": "Ромашка"}}]
    import_rows(catalog, rows)
    result = import_rows(catalog, rows)
    assert result.unchanged == 1
    assert CatalogRow.objects.count() == 1


def test_build_error_file(catalog):
    errors = [{"row": 3, "data": {"code": "", "name": "X"}, "errors": {"code": "обязательное поле"}}]
    content = build_error_file(catalog, errors)
    assert content[:2] == b"PK"  # xlsx = zipы


def test_import_full_replace_deletes_missing(catalog):
    CatalogRow.objects.create(
        catalog=catalog, key_data={"code": "OLD"}, key_hash="",
        data={"code": "OLD", "name": "Старая"}, status=CatalogRow.Status.COMPLETE,
    )
    rows = [{"row_number": 2, "data": {"code": "C1", "name": "Ромашка"}}]
    result = import_rows(catalog, rows, full_replace=True)
    assert result.created == 1
    assert result.deleted == 1
    active = CatalogRow.objects.filter(catalog=catalog, deleted_at__isnull=True)
    assert active.count() == 1
    assert active.first().data["code"] == "C1"


def test_import_resurrects_soft_deleted_row(catalog):
    """Мягко удалённая строка с тем же ключом возвращается при повторном импорте."""
    CatalogRow.objects.create(
        catalog=catalog, key_data={"code": "X"}, key_hash="",
        data={"code": "X", "name": "Старое"}, status=CatalogRow.Status.COMPLETE,
        deleted_at=__import__("django.utils.timezone", fromlist=["now"]).now(),
    )
    rows = [{"row_number": 2, "data": {"code": "X", "name": "Новое"}}]
    result = import_rows(catalog, rows, full_replace=True)
    assert result.updated == 1
    active = CatalogRow.objects.filter(catalog=catalog, deleted_at__isnull=True, key_data__code="X")
    assert active.exists()
    assert active.first().data["name"] == "Новое"
import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from catalogs.models import Catalog, CatalogColumn, CatalogRow, AuditLog

User = get_user_model()


@pytest.fixture
def staff(db):
    return User.objects.create_user(username="staff", password="pass", is_staff=True)


@pytest.fixture
def plain(db):
    return User.objects.create_user(username="plain", password="pass")


@pytest.fixture
def client_staff(staff):
    c = Client()
    c.force_login(staff)
    return c


@pytest.fixture
def client_plain(plain):
    c = Client()
    c.force_login(plain)
    return c


@pytest.fixture
def catalog(db):
    c = Catalog.objects.create(code="contractors", name="Контрагенты", status=Catalog.Status.ACTIVE)
    CatalogColumn.objects.create(catalog=c, code="code", name="Код", data_type="string", is_key=True, is_required=True, order=0)
    CatalogColumn.objects.create(catalog=c, code="name", name="Наименование", data_type="string", is_required=True, order=1)
    CatalogColumn.objects.create(catalog=c, code="inn", name="ИНН", data_type="regex", regex_pattern=r"\d{10}", order=2)
    return c


@pytest.fixture
def row(catalog):
    return CatalogRow.objects.create(
        catalog=catalog, key_data={"code": "C1"}, key_hash="a" * 64,
        data={"code": "C1", "name": "Ромашка", "inn": "1234567890"},
        status=CatalogRow.Status.COMPLETE,
    )


def test_patch_row_success(client_staff, row):
    resp = client_staff.patch(
        f"/api/rows/{row.id}/",
        data={"column_code": "name", "value": "Лютик", "comment": "переименовали"},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["value"] == "Лютик"
    assert body["error"] is None
    row.refresh_from_db()
    assert row.data["name"] == "Лютик"
    assert AuditLog.objects.filter(object_id=str(row.id)).exists()


def test_patch_row_validation_error(client_staff, row):
    resp = client_staff.patch(
        f"/api/rows/{row.id}/",
        data={"column_code": "inn", "value": "123", "comment": ""},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["error"] is not None
    row.refresh_from_db()
    assert row.data["inn"] == "1234567890"  # не изменилось


def test_patch_row_required_empty(client_staff, row):
    resp = client_staff.patch(
        f"/api/rows/{row.id}/",
        data={"column_code": "name", "value": "", "comment": ""},
        content_type="application/json",
    )
    body = resp.json()
    assert body["error"] is not None
    row.refresh_from_db()
    assert row.status == CatalogRow.Status.COMPLETE  # не изменился


def test_patch_row_forbidden_for_plain(client_plain, row):
    resp = client_plain.patch(
        f"/api/rows/{row.id}/",
        data={"column_code": "name", "value": "X"},
        content_type="application/json",
    )
    assert resp.status_code == 403


def test_patch_row_sets_incomplete_on_required_clear(client_staff, catalog):
    r = CatalogRow.objects.create(
        catalog=catalog, key_data={"code": "C2"}, key_hash="b" * 64,
        data={"code": "C2", "name": "X"}, status=CatalogRow.Status.COMPLETE,
    )
    resp = client_staff.patch(
        f"/api/rows/{r.id}/",
        data={"column_code": "name", "value": "", "comment": ""},
        content_type="application/json",
    )
    # name обязательное — должна быть ошибка, статус не меняется
    assert resp.json()["error"]


def test_create_row(client_staff, catalog):
    resp = client_staff.post(
        f"/api/catalogs/{catalog.code}/rows/",
        data={"data": {"code": "C9", "name": "Новая", "inn": "1111111111"}, "comment": ""},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert CatalogRow.objects.filter(catalog=catalog, key_data__code="C9").exists()


def test_create_row_duplicate(client_staff, catalog, row):
    resp = client_staff.post(
        f"/api/catalogs/{catalog.code}/rows/",
        data={"data": {"code": "C1", "name": "Дубль"}, "comment": ""},
        content_type="application/json",
    )
    assert resp.status_code == 409


def test_delete_row_soft(client_staff, row):
    resp = client_staff.post(
        f"/api/rows/{row.id}/delete/",
        data={"comment": "больше не нужен"},
        content_type="application/json",
    )
    assert resp.status_code == 200
    row.refresh_from_db()
    assert row.deleted_at is not None
    assert row.status == CatalogRow.Status.TO_DELETE


def test_patch_key_field_forbidden(client_staff, catalog, row):
    key_col = catalog.columns.filter(is_key=True).first()
    assert key_col, "в фикстуре catalog должна быть ключевая колонка"
    old = row.data.get(key_col.code)

    resp = client_staff.patch(
        f"/api/rows/{row.id}/",
        data={"column_code": key_col.code, "value": "HACKED"},
        content_type="application/json",
    )
    assert resp.status_code == 400
    row.refresh_from_db()
    assert row.data.get(key_col.code) == old


def test_editor_can_patch_own_catalog(db, catalog, row):
    editor = User.objects.create_user(username="editor", password="pass")
    catalog.editors.add(editor)
    c = Client()
    c.force_login(editor)

    resp = c.patch(
        f"/api/rows/{row.id}/",
        data={"column_code": "name", "value": "Лютик", "comment": ""},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    row.refresh_from_db()
    assert row.data["name"] == "Лютик"


def test_editor_cannot_patch_other_catalog(db, catalog, row):
    editor = User.objects.create_user(username="editor2", password="pass")
    catalog.editors.add(editor)

    other = Catalog.objects.create(code="other", name="Другой", status=Catalog.Status.ACTIVE)
    CatalogColumn.objects.create(catalog=other, code="code", name="Код", data_type="string", is_key=True, is_required=True)
    other_row = CatalogRow.objects.create(
        catalog=other, key_data={"code": "O1"}, key_hash="", data={"code": "O1"},
        status=CatalogRow.Status.COMPLETE,
    )

    c = Client()
    c.force_login(editor)
    resp = c.patch(
        f"/api/rows/{other_row.id}/",
        data={"column_code": "code", "value": "HACK"},
        content_type="application/json",
    )
    assert resp.status_code == 403
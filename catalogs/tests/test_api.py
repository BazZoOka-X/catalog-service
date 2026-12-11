import pytest
from django.test import Client
from django.urls import reverse

from catalogs.models import Catalog, CatalogColumn, CatalogRow


@pytest.fixture
def catalog(db):
    c = Catalog.objects.create(code="contractors", name="Контрагенты", status=Catalog.Status.ACTIVE)
    CatalogColumn.objects.create(
        catalog=c, code="code", name="Код", data_type="string", is_key=True, is_required=True, order=0,
    )
    CatalogColumn.objects.create(
        catalog=c, code="name", name="Наименование", data_type="string", is_required=True, order=1,
    )
    CatalogColumn.objects.create(
        catalog=c, code="inn", name="ИНН", data_type="regex", regex_pattern=r"\d{10}", order=2,
    )
    return c


@pytest.fixture
def client():
    return Client()


@pytest.fixture
def auth_headers(settings):
    return {"HTTP_AUTHORIZATION": f"Bearer {settings.AIRFLOW_API_TOKEN}"}


def test_upsert_creates_rows(client, catalog, auth_headers):
    payload = {"rows": [
        {"data": {"code": "C001", "name": "ООО Ромашка", "inn": "1234567890"}},
        {"data": {"code": "C002", "name": "ООО Лютик"}},
    ]}
    resp = client.post(
        f"/api/catalogs/{catalog.code}/upsert/",
        data=payload, content_type="application/json", **auth_headers,
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["created"] == 2
    assert body["errors"] == []
    assert CatalogRow.objects.filter(catalog=catalog).count() == 2


def test_upsert_idempotent(client, catalog, auth_headers):
    payload = {"rows": [{"data": {"code": "C001", "name": "ООО Ромашка"}}]}
    client.post(f"/api/catalogs/{catalog.code}/upsert/", data=payload, content_type="application/json", **auth_headers)
    resp = client.post(f"/api/catalogs/{catalog.code}/upsert/", data=payload, content_type="application/json", **auth_headers)
    body = resp.json()
    assert body["unchanged"] == 1
    assert CatalogRow.objects.count() == 1


def test_upsert_missing_key_returns_error(client, catalog, auth_headers):
    payload = {"rows": [{"data": {"name": "Без кода"}}]}
    resp = client.post(
        f"/api/catalogs/{catalog.code}/upsert/",
        data=payload, content_type="application/json", **auth_headers,
    )
    body = resp.json()
    assert body["created"] == 0
    assert len(body["errors"]) == 1
    assert "code" in body["errors"][0]["errors"]


def test_upsert_invalid_data_returns_error(client, catalog, auth_headers):
    payload = {"rows": [{"data": {"code": "C003", "name": "X", "inn": "123"}}]}
    resp = client.post(
        f"/api/catalogs/{catalog.code}/upsert/",
        data=payload, content_type="application/json", **auth_headers,
    )
    body = resp.json()
    assert body["errors"][0]["errors"]["inn"]


def test_snapshot_returns_rows(client, catalog, auth_headers):
    CatalogRow.objects.create(
        catalog=catalog,
        key_data={"code": "C001"},
        key_hash="a" * 64,
        data={"code": "C001", "name": "ООО Ромашка"},
        status=CatalogRow.Status.COMPLETE,
    )
    resp = client.get(f"/api/catalogs/{catalog.code}/rows/", **auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    assert body["rows"][0]["key_data"] == {"code": "C001"}


def test_upsert_resurrects_soft_deleted_row(client, catalog, auth_headers):
    from django.utils import timezone

    CatalogRow.objects.create(
        catalog=catalog,
        key_data={"code": "C099"},
        key_hash="z" * 64,
        data={"code": "C099", "name": "Старое"},
        status=CatalogRow.Status.COMPLETE,
        deleted_at=timezone.now(),
    )
    payload = {"rows": [{"data": {"code": "C099", "name": "Возвращённое"}}]}
    resp = client.post(
        f"/api/catalogs/{catalog.code}/upsert/",
        data=payload, content_type="application/json", **auth_headers,
    )
    assert resp.status_code == 200, resp.content
    row = CatalogRow.objects.get(catalog=catalog, key_data__code="C099")
    assert row.deleted_at is None
    assert row.data["name"] == "Возвращённое"


def test_no_auth_returns_401(client, catalog):
    resp = client.get(f"/api/catalogs/{catalog.code}/rows/")
    assert resp.status_code == 401
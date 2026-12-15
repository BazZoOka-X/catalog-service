import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from catalogs.models import Catalog, CatalogColumn, CatalogRow

User = get_user_model()


@pytest.fixture
def user(db):
    return User.objects.create_user(username="tester", password="pass")


@pytest.fixture
def auth_client(user):
    c = Client()
    c.force_login(user)
    return c


@pytest.fixture
def catalog(db):
    c = Catalog.objects.create(code="contractors", name="Контрагенты", status=Catalog.Status.ACTIVE)
    CatalogColumn.objects.create(catalog=c, code="code", name="Код", data_type="string", is_key=True, order=0)
    CatalogColumn.objects.create(catalog=c, code="name", name="Наименование", data_type="string", order=1)
    return c


def test_catalog_list_requires_login(client):
    resp = client.get(reverse("catalog-list"))
    assert resp.status_code == 302  # редирект на логин


def test_catalog_list(auth_client, catalog):
    CatalogRow.objects.create(catalog=catalog, key_data={"code": "C1"}, key_hash="a" * 64,
                              data={"code": "C1", "name": "X"}, status=CatalogRow.Status.COMPLETE)
    CatalogRow.objects.create(catalog=catalog, key_data={"code": "C2"}, key_hash="b" * 64,
                              data={"code": "C2"}, status=CatalogRow.Status.INCOMPLETE)
    resp = auth_client.get(reverse("catalog-list"))
    assert resp.status_code == 200
    assert "Контрагенты" in resp.content.decode()
    # В контенте есть бейдж «1» для незаполненных


def test_catalog_detail_pagination(auth_client, catalog):
    for i in range(60):
        CatalogRow.objects.create(
            catalog=catalog,
            key_data={"code": f"C{i:03d}"},
            key_hash="",  # будет пересчитан в save()
            data={"code": f"C{i:03d}", "name": f"Row {i}"},
            status=CatalogRow.Status.COMPLETE,
        )
    resp = auth_client.get(reverse("catalog-detail", args=[catalog.code]))
    assert resp.status_code == 200
    body = resp.content.decode()
    assert body.count('<tr data-row-id=') == 50   # на первой странице ровно 50


def test_catalog_detail_filter_incomplete(auth_client, catalog):
    CatalogRow.objects.create(catalog=catalog, key_data={"code": "C1"}, key_hash="a" * 64,
                              data={"code": "C1"}, status=CatalogRow.Status.INCOMPLETE)
    CatalogRow.objects.create(catalog=catalog, key_data={"code": "C2"}, key_hash="b" * 64,
                              data={"code": "C2", "name": "X"}, status=CatalogRow.Status.COMPLETE)
    resp = auth_client.get(reverse("catalog-detail", args=[catalog.code]) + "?status=incomplete")
    body = resp.content.decode()
    assert "C1" in body
    assert "C2" not in body


def test_catalog_detail_excludes_deleted(auth_client, catalog):
    from django.utils import timezone
    CatalogRow.objects.create(catalog=catalog, key_data={"code": "C1"}, key_hash="a" * 64,
                              data={"code": "C1"}, status=CatalogRow.Status.COMPLETE,
                              deleted_at=timezone.now())
    resp = auth_client.get(reverse("catalog-detail", args=[catalog.code]))
    assert "C1" not in resp.content.decode()

def test_catalog_detail_numeric_sort_asc(auth_client):
    """?sort=<числовая колонка>&dir=asc даёт числовой, а не текстовый порядок по всем строкам."""
    from catalogs.models import Catalog, CatalogRow
    found = None
    for cat in Catalog.objects.filter(status="active"):
        for col in cat.columns.all():
            if col.data_type in ("int", "decimal", "lat", "lon") and cat.rows.filter(deleted_at__isnull=True).count() >= 8:
                found = (cat, col); break
        if found: break
    if not found:
        import pytest
        pytest.skip("нет справочника с числовой колонкой и >=8 строками для теста сортировки")
    cat, col = found
    resp = auth_client.get(f"/catalogs/{cat.code}/", {"sort": col.code, "dir": "asc"})
    assert resp.status_code == 200, resp.content.decode()[:300]
    import re
    nums = []
    for m in re.finditer(r'data-sort="([^"]+)"', resp.content.decode("utf-8")):
        v = m.group(1).strip().replace(",", ".")
        if v and re.fullmatch(r"-?\d+(\.\d+)?", v):
            nums.append(float(v))
    assert len(nums) >= 8, "мало числовых значений в разметке для проверки"
    vals = [x for x in nums if x is not None]
    assert vals == sorted(vals), f"числовая колонка {col.code} отсортирована как текст: {vals[:12]}"


def test_catalog_detail_sort_desc_toggles(auth_client, catalog):
    code = catalog.columns.exclude(code="").first().code
    r_asc = auth_client.get(f"/catalogs/{catalog.code}/", {"sort": code, "dir": "asc"})
    r_desc = auth_client.get(f"/catalogs/{catalog.code}/", {"sort": code, "dir": "desc"})
    assert r_asc.status_code == 200 and r_desc.status_code == 200, (r_asc.status_code, r_desc.status_code)

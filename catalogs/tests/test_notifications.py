from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core import mail
from django.utils import timezone

from catalogs.models import Catalog, CatalogRow
from catalogs.tasks import check_stale_rows


@pytest.fixture
def catalog(db):
    return Catalog.objects.create(code="contractors", name="Контрагенты", status=Catalog.Status.ACTIVE)


@pytest.fixture
def stale_catalog(catalog):
    catalog.status = Catalog.Status.ACTIVE
    catalog.notification_email = "resp@example.com"
    catalog.stale_days = 7
    catalog.bitrix_responsible_id = 42
    catalog.save()
    return catalog


@pytest.fixture
def stale_row(stale_catalog):
    row = CatalogRow.objects.create(
        catalog=stale_catalog,
        key_data={"code": "S1"},
        key_hash="",
        data={"code": "S1"},
        status=CatalogRow.Status.INCOMPLETE,
    )
    # состарим
    CatalogRow.objects.filter(pk=row.pk).update(
        updated_at=timezone.now() - timedelta(days=30),
    )
    row.refresh_from_db()
    return row


def test_check_stale_rows_sends_email(stale_catalog, stale_row, mailoutbox):
    result = check_stale_rows()
    assert len(mailoutbox) == 1
    assert "Зависшие строки" in mailoutbox[0].subject
    assert mailoutbox[0].to == ["resp@example.com"]
    assert result[0]["email"] is True


def test_check_stale_rows_no_email_when_fresh(stale_catalog, stale_row):
    CatalogRow.objects.filter(pk=stale_row.pk).update(updated_at=timezone.now())
    with patch("catalogs.services.notifications.requests.post") as mock_post:
        result = check_stale_rows()
    assert result == []
    mock_post.assert_not_called()


@patch("catalogs.services.notifications.requests.post")
def test_check_stale_rows_bitrix(mock_post, settings, stale_catalog, stale_row):
    settings.BITRIX_WEBHOOK_URL = "https://example.bitrix24.ru/rest/1/tok"
    mock_post.return_value.ok = True
    mock_post.return_value.json.return_value = {"result": {"task": {"id": 1}}}
    mock_post.return_value.raise_for_status = lambda: None

    result = check_stale_rows()
    assert result[0]["bitrix"] is True
    called_url = mock_post.call_args[0][0]
    assert called_url.endswith("/tasks.task.add.json")
    assert mock_post.call_args[1]["json"]["fields"]["RESPONSIBLE_ID"] == 42


def test_bitrix_disabled_without_responsible(stale_catalog, stale_row):
    stale_catalog.bitrix_responsible_id = None
    stale_catalog.save()
    with patch("catalogs.services.notifications.requests.post") as mock_post:
        result = check_stale_rows()
    assert result[0]["bitrix"] is False
    mock_post.assert_not_called()
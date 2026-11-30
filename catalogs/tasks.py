from celery import shared_task
from datetime import timedelta
from django.utils import timezone

from .models import Catalog, CatalogRow
from .services.notifications import notify_stale_rows
from catalogs.services.excel_import import run_import_job


@shared_task
def import_excel_task(job_id: str) -> None:
    run_import_job(job_id)





@shared_task
def check_stale_rows():
    """Раз в день: для каждого active-справочника ищем зависшие incomplete-строки."""
    threshold = timezone.now()
    summary = []

    for catalog in Catalog.objects.filter(status=Catalog.Status.ACTIVE):
        stale_days = catalog.stale_days or 7
        cutoff = threshold - timedelta(days=stale_days)

        qs = CatalogRow.objects.filter(
            catalog=catalog,
            deleted_at__isnull=True,
            status=CatalogRow.Status.INCOMPLETE,
            updated_at__lt=cutoff,
        )
        count = qs.count()
        if count == 0:
            continue

        oldest = qs.order_by("updated_at").values_list("updated_at", flat=True).first()
        result = notify_stale_rows(catalog, count, oldest)
        summary.append({"catalog": catalog.code, "rows": count, **result})

    return summary
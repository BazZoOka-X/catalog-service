from celery import shared_task

from catalogs.services.excel_import import run_import_job


@shared_task
def import_excel_task(job_id: str) -> None:
    run_import_job(job_id)
#catalogs\views.py
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .models import Catalog, CatalogColumn, CatalogRow, ImportJob
from .services.excel_import import run_import_job
from .tasks import import_excel_task


def _can_edit(user, catalog: Catalog) -> bool:
    return catalog.can_user_edit(user)


# ---------- Список и страница справочника ----------

@login_required
def catalog_list(request):
    catalogs = (
        Catalog.objects
        .filter(status=Catalog.Status.ACTIVE)
        .annotate(
            total_rows=Count("rows", filter=Q(rows__deleted_at__isnull=True)),
            incomplete_rows=Count(
                "rows",
                filter=Q(rows__deleted_at__isnull=True, rows__status=CatalogRow.Status.INCOMPLETE),
            ),
        )
        .order_by("name")
    )
    return render(request, "catalogs/catalog_list.html", {"catalogs": catalogs})


@login_required
def catalog_detail(request, code: str):
    catalog = get_object_or_404(Catalog, code=code, status=Catalog.Status.ACTIVE)

    status_filter = request.GET.get("status", "").strip()
    qs = CatalogRow.objects.filter(catalog=catalog, deleted_at__isnull=True)
    valid_statuses = {s.value for s in CatalogRow.Status}
    if status_filter in valid_statuses:
        qs = qs.filter(status=status_filter)
    qs = qs.order_by("-updated_at")

    paginator = Paginator(qs, 50)
    page = paginator.get_page(request.GET.get("page", 1))

    columns = list(catalog.columns.all().order_by("order"))

    # Для колонок-ссылок (fk) — допустимые значения: бизнес-ключи целевого справочника.
    fk_options = {}
    for col in columns:
        if col.data_type == CatalogColumn.DataType.FK and col.fk_catalog_id:
            key_col = col.fk_catalog.columns.filter(is_key=True).order_by("order").first()
            if key_col is not None:
                values = col.fk_catalog.rows.filter(deleted_at__isnull=True).values_list("data", flat=True)
                opts = {row.get(key_col.code) for row in values if row.get(key_col.code) not in (None, "")}
                fk_options[col.code] = sorted(opts, key=str)

    for col in columns:
        col.fk_opts = fk_options.get(col.code, [])

    def cell_display(value):
        if isinstance(value, list):
            return ", ".join(str(v) for v in value)
        return value

    rows_prepared = [
        {
            "id": str(row.id),
            "status": row.status,
            "updated_at": row.updated_at,
            "values": [
                {
                    "code": col.code,
                    "value": row.data.get(col.code),
                    "display": cell_display(row.data.get(col.code)),
                    "is_key": col.is_key,
                    "data_type": col.data_type,
                    "options": fk_options.get(col.code, []),
                }
                for col in columns
            ],
        }
        for row in page
    ]

    incomplete_count = CatalogRow.objects.filter(
        catalog=catalog, deleted_at__isnull=True, status=CatalogRow.Status.INCOMPLETE,
    ).count()

    context = {
        "catalog": catalog,
        "columns": columns,
        "page": page,
        "rows": rows_prepared,
        "status_filter": status_filter,
        "status_choices": CatalogRow.Status.choices,
        "incomplete_count": incomplete_count,
        "can_edit": _can_edit(request.user, catalog),
        "fk_options": fk_options,
    }
    return render(request, "catalogs/catalog_detail.html", context)


# ---------- Импорт Excel ----------

@login_required
@require_http_methods(["GET", "POST"])
def import_excel(request, code: str):
    catalog = get_object_or_404(Catalog, code=code)
    if not _can_edit(request.user, catalog):
        raise PermissionDenied

    if request.method == "POST":
        file = request.FILES.get("file")
        if not file:
            messages.error(request, "Файл не выбран")
            return redirect("catalog-import", code=code)

        max_bytes = settings.EXCEL_IMPORT_MAX_FILE_SIZE_MB * 1024 * 1024
        if file.size > max_bytes:
            messages.error(request, f"Файл больше {settings.EXCEL_IMPORT_MAX_FILE_SIZE_MB} МБ")
            return redirect("catalog-import", code=code)

        job = ImportJob.objects.create(catalog=catalog, user=request.user, file=file)

        # Синхронно для маленьких, асинхронно для больших
        if file.size <= settings.EXCEL_IMPORT_SYNC_THRESHOLD * 1024:
            run_import_job(str(job.id))
        else:
            import_excel_task.delay(str(job.id))

        return redirect("catalog-import-status", job_id=job.id)

    return render(request, "catalogs/import_form.html", {"catalog": catalog})


@login_required
def import_status(request, job_id):
    job = get_object_or_404(ImportJob, pk=job_id)
    return render(request, "catalogs/import_status.html", {"job": job})


def help_page(request):
    """Страница с описанием сервиса и подсказками."""
    return render(request, "catalogs/help.html")
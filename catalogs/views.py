#catalogs\views.py
import io

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Case, Count, F, FloatField, IntegerField, Q, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods
from openpyxl import Workbook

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

    editor_ids = set()
    if request.user.is_authenticated:
        editor_ids = set(
            Catalog.objects.filter(editors=request.user).values_list("id", flat=True)
        )

    return render(
        request,
        "catalogs/catalog_list.html",
        {"catalogs": catalogs, "editor_ids": editor_ids},
    )


@login_required
def catalog_detail(request, code: str):
    catalog = get_object_or_404(Catalog, code=code, status=Catalog.Status.ACTIVE)

    status_filter = request.GET.get("status", "").strip()
    search = request.GET.get("q", "").strip()
    show_deleted = request.GET.get("deleted", "") == "1"

    columns = list(catalog.columns.all().order_by("order"))

    if show_deleted:
        qs = CatalogRow.objects.filter(catalog=catalog, deleted_at__isnull=False)
    else:
        qs = CatalogRow.objects.filter(catalog=catalog, deleted_at__isnull=True)
        valid_statuses = {s.value for s in CatalogRow.Status}
        if status_filter in valid_statuses:
            qs = qs.filter(status=status_filter)

    if search:
        q = Q()
        for col in columns:
            q |= Q(**{f"data__{col.code}__icontains": search})
        qs = qs.filter(q)

    qs = qs.annotate(
        _incomplete_first=Case(
            When(status=CatalogRow.Status.INCOMPLETE, then=0),
            default=1,
            output_field=IntegerField(),
        )
    )

    # Сортировка по всему набору на сервере: ?sort=<code_колонки>&dir=asc|desc
    # (теряется лишь «пустые вниз» для SQLite — там БД локально кладёт NULL как надо;
    # на PostgreSQL nulls_last явный).
    sort_code = request.GET.get("sort", "").strip()
    sort_dir = request.GET.get("dir", "asc").strip()
    allowed_sorts = {col.code for col in columns} | {"updated_at"}
    if sort_code in allowed_sorts:
        if sort_code == "updated_at":
            key = F("updated_at")
        elif sort_code in {col.code for col in columns if col.data_type in ("int", "decimal", "lat", "lon")}:
            # JSONB-значения сортируются как текст json_extract → числовые колонки кастуем в число.
            key = Cast(KeyTextTransform(sort_code, "data"), output_field=FloatField())
        else:
            key = F(f"data__{sort_code}")
        if sort_dir == "desc":
            key_order = key.desc(nulls_last=True)
        else:
            key_order = key.asc(nulls_last=True)
        qs = qs.order_by("_incomplete_first", key_order)
    else:
        qs = qs.order_by("_incomplete_first", "-updated_at")

    paginator = Paginator(qs, 50)
    page = paginator.get_page(request.GET.get("page", 1))

    # Для колонок-ссылок (fk) — допустимые значения: бизнес-ключи целевого справочника.
    fk_options = {}
    list_options = {}
    suggest_options = {}
    for col in columns:
        if col.fk_column_id:
            target_col = col.fk_column
            values = target_col.catalog.rows.filter(deleted_at__isnull=True).values_list("data", flat=True)
            opts = {row.get(target_col.code) for row in values if row.get(target_col.code) not in (None, "")}
            fk_options[col.code] = sorted(opts, key=str)

    for col in columns:
        col.fk_opts = fk_options.get(col.code, [])

    # Варианты для подсказок при вводе:
    # - для любой колонки: значения, уже встречавшиеся в колонке;
    # - для fk: дополнительно значения целевого справочника (чтобы dropdown fk был сразу виден);
    # - для list: ещё enum_values колонки.
    suggest_options = {}
    fk_by_code = {code: opts for code, opts in fk_options.items()}
    list_options = {}
    for col in columns:
        opts = set()
        if col.fk_column_id and col.code in fk_by_code:
            opts.update(fk_by_code[col.code])
        if col.data_type == CatalogColumn.DataType.LIST and isinstance(col.enum_values, list):
            for item in col.enum_values:
                if isinstance(item, dict) and item.get("code"):
                    opts.add(str(item["code"]))
                elif item is not None:
                    opts.add(str(item))
        if col.data_type not in (CatalogColumn.DataType.BOOL,):
            try:
                existing = (
                    catalog.rows.filter(deleted_at__isnull=True)
                    .values_list("data__" + col.code, flat=True)
                )
                for v in existing:
                    if v is None or v == "":
                        continue
                    if isinstance(v, list):
                        opts.update(str(x).strip() for x in v if str(x).strip())
                    else:
                        opts.add(str(v).strip())
            except Exception:
                pass
        if opts:
            suggest_options[col.code] = sorted(opts, key=str)
        if col.data_type == CatalogColumn.DataType.LIST:
            list_options[col.code] = sorted(opts, key=str)

    for col in columns:
        col.fk_opts = fk_options.get(col.code, [])
        col.list_opts = list_options.get(col.code, [])
        col.suggest_opts = suggest_options.get(col.code, [])

    def list_value(value):
        if isinstance(value, list):
            return [str(v) for v in value if str(v).strip()]
        if value is None or value == "":
            return []
        return [str(v).strip() for v in str(value).split(",") if str(v).strip()]

    def _fmt_date_iso(v):
        if isinstance(v, str) and len(v) == 10 and v[4] == "-" and v[7] == "-":
            return f"{v[8:10]}.{v[5:7]}.{v[0:4]}"
        return v

    def cell_display(value, col=None):
        if isinstance(value, list):
            return ", ".join(str(v) for v in value)
        if col is not None and col.data_type == CatalogColumn.DataType.DATE and isinstance(value, str):
            return _fmt_date_iso(value)
        return value

    comments_by_row = {}
    rows_prepared = []
    for row in page:
        comments = list(row.comments.select_related("author").order_by("-created_at"))
        comments_by_row[str(row.id)] = [
            {
                "author": c.author.username,
                "comment": c.comment,
                "created_at": c.created_at.strftime("%Y-%m-%d %H:%M"),
            }
            for c in comments
        ]
        rows_prepared.append({
            "id": str(row.id),
            "status": row.status,
            "updated_at": row.updated_at,
            "deleted_at": row.deleted_at,
            "comments_count": len(comments),
            "values": [
                {
                    "code": col.code,
                    "value": row.data.get(col.code),
                    "display": cell_display(row.data.get(col.code), col),
                    "list_value": list_value(row.data.get(col.code)),
                    "is_key": col.is_key,
                    "data_type": col.data_type,
                    "is_ref": bool(col.fk_column_id),
                    "options": fk_options.get(col.code, []),
                    "list_options": list_options.get(col.code, []),
                    "suggest_options": suggest_options.get(col.code, []),
                }
                for col in columns
            ],
        })

    incomplete_count = CatalogRow.objects.filter(
        catalog=catalog, deleted_at__isnull=True, status=CatalogRow.Status.INCOMPLETE,
    ).count()

    params = request.GET.copy()
    params.pop("page", None)
    query_string = params.urlencode()

    context = {
        "catalog": catalog,
        "columns": columns,
        "page": page,
        "rows": rows_prepared,
        "status_filter": status_filter,
        "status_choices": CatalogRow.Status.choices,
        "incomplete_count": incomplete_count,
        "can_edit": _can_edit(request.user, catalog),
        "edit_blocked": catalog.is_edit_blocked(),
        "fk_options": fk_options,
        "search": search,
        "show_deleted": show_deleted,
        "comments_by_row": comments_by_row,
        "query_string": query_string,
        "sort_key": sort_code if sort_code in allowed_sorts else "",
        "sort_dir": sort_dir if sort_code in allowed_sorts else "",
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

        full_replace = request.POST.get("full_replace") == "1"
        job = ImportJob.objects.create(
            catalog=catalog, user=request.user, file=file, full_replace=full_replace,
        )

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


def _export_cell(value):
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return value


@login_required
def export_excel(request, code: str):
    """Выгружает строки справочника в Excel (заголовки — названия колонок)."""
    catalog = get_object_or_404(Catalog, code=code, status=Catalog.Status.ACTIVE)
    columns = list(catalog.columns.all().order_by("order"))
    rows = CatalogRow.objects.filter(catalog=catalog, deleted_at__isnull=True).order_by("created_at")

    wb = Workbook()
    ws = wb.active
    ws.title = catalog.code[:31] or "Справочник"
    ws.append([col.name or col.code for col in columns])

    for row in rows:
        ws.append([_export_cell(row.data.get(col.code)) for col in columns])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    response = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{catalog.code}.xlsx"'
    return response
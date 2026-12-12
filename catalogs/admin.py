from django.contrib import admin

from .models import AuditLog, Catalog, CatalogColumn, CatalogRow, CatalogRowComment


class CatalogColumnInline(admin.StackedInline):
    model = CatalogColumn
    fk_name = "catalog"
    extra = 0
    autocomplete_fields = ["fk_column"]
    fields = [
        ("code", "name"),
        ("data_type", "is_key", "is_required", "order"),
        ("regex_pattern", "enum_values", "fk_column", "help_text"),
    ]

    class Media:
        css = {"all": ("css/admin_extra.css",)}


@admin.register(Catalog)
class CatalogAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "status", "updated_at")
    list_filter = ("status",)
    search_fields = ("code", "name")
    filter_horizontal = ["editors"]
    inlines = [CatalogColumnInline]


@admin.register(CatalogColumn)
class CatalogColumnAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "catalog", "data_type", "is_key", "is_required", "order")
    list_filter = ("data_type", "catalog")
    search_fields = ("code", "name", "catalog__code", "catalog__name")
    fieldsets = (
        (None, {"fields": ("catalog", "code", "name", "help_text")}),
        ("Тип и валидация", {"fields": ("data_type", "is_key", "is_required", "order", "regex_pattern", "enum_values")}),
        ("Ссылка на другой справочник", {"fields": ("fk_column",)}),
    )
    autocomplete_fields = ["fk_column"]


@admin.register(CatalogRow)
class CatalogRowAdmin(admin.ModelAdmin):
    list_display = ("catalog", "key_hash", "status", "updated_at", "deleted_at")
    list_filter = ("catalog", "status")
    search_fields = ("key_hash",)
    readonly_fields = ("key_hash", "created_at", "updated_at")


admin.site.register(CatalogRowComment)
admin.site.register(AuditLog)

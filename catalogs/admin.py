from django.contrib import admin

from .models import Catalog, CatalogColumn, CatalogRow, CatalogRowComment, AuditLog


class CatalogColumnInline(admin.TabularInline):
    model = CatalogColumn
    fk_name = "catalog"
    extra = 0


@admin.register(Catalog)
class CatalogAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "status", "updated_at")
    list_filter = ("status",)
    search_fields = ("code", "name")
    filter_horizontal = ["editors"]
    inlines = [CatalogColumnInline]


@admin.register(CatalogRow)
class CatalogRowAdmin(admin.ModelAdmin):
    list_display = ("catalog", "key_hash", "status", "updated_at", "deleted_at")
    list_filter = ("catalog", "status")
    search_fields = ("key_hash",)
    readonly_fields = ("key_hash", "created_at", "updated_at")


admin.site.register(CatalogRowComment)
admin.site.register(AuditLog)
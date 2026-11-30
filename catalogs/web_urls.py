from django.urls import path

from . import views

urlpatterns = [
    path("catalogs/<slug:code>/import/", views.import_excel, name="catalog-import"),
    path("catalogs/", views.catalog_list, name="catalog-list"),
    path("catalogs/<slug:code>/", views.catalog_detail, name="catalog-detail"),
    path("catalogs/import/<uuid:job_id>/", views.import_status, name="catalog-import-status"),
]
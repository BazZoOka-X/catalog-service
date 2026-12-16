# config/urls.py
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.views import LogoutView
from django.shortcuts import redirect
from django.urls import include, path
from django.views.generic import RedirectView


class GetLogoutView(LogoutView):
    """Выход по GET (ссылка в шапке): гасим сессию и ведём на чистый логин."""

    def get(self, request, *args, **kwargs):
        auth_logout(request)
        return redirect("/accounts/login/")


urlpatterns = [
    path("", RedirectView.as_view(pattern_name="catalog-list", permanent=False)),
    path("admin/", admin.site.urls),
    path("api/", include("catalogs.urls")),
    path("", include("catalogs.web_urls")),
    path("accounts/logout/", GetLogoutView.as_view(), name="logout"),
    path("accounts/", include("django.contrib.auth.urls")),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
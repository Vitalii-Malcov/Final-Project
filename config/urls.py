from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

urlpatterns = [
    # Startseite: weiter zur interaktiven API-Dokumentation (Swagger UI). Nicht permanent (302),
    # damit Browser das Ziel später ohne Cache ändern können.
    path('', RedirectView.as_view(pattern_name='swagger-ui', permanent=False)),
    # API-Dokumentation (öffentlich, ohne Token): OpenAPI-Schema, Swagger UI und ReDoc.
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
    path('admin/', admin.site.urls),
    # Version in the URL (v1): when the API changes incompatibly, v2 appears and old clients do not break.
    path('api/v1/', include('apps.routers')),
]

# Django looks for these names in the root urls.py. They work only with DEBUG=False
# (with DEBUG=True Django shows its own detailed error page).
handler404 = 'apps.core.views.not_found'
handler500 = 'apps.core.views.server_error'

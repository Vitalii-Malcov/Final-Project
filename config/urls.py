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
    # Версия в URL (v1): когда API изменится несовместимо, появится v2, а старые клиенты не сломаются.
    path('api/v1/', include('apps.routers')),
]

# Эти имена Django ищет в корневом urls.py. Работают только при DEBUG=False
# (при DEBUG=True Django показывает свою подробную страницу ошибки).
handler404 = 'apps.core.views.not_found'
handler500 = 'apps.core.views.server_error'

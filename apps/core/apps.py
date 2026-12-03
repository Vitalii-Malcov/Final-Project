from django.apps import AppConfig


class CoreConfig(AppConfig):
    # Полный путь: приложение лежит внутри пакета apps/, поэтому не просто 'core'.
    # Без этого Django не найдёт модуль и выдаст ModuleNotFoundError.
    name = 'apps.core'

    def ready(self):
        # Import registriert die JWT-Erweiterung für die OpenAPI-Dokumentation (drf-spectacular).
        from apps.core import openapi  # noqa: F401

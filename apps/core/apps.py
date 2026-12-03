from django.apps import AppConfig


class CoreConfig(AppConfig):
    # Full path: the app lives inside the apps/ package, so not just 'core'.
    # Without it Django cannot find the module and raises ModuleNotFoundError.
    name = 'apps.core'

    def ready(self):
        # Import registriert die JWT-Erweiterung für die OpenAPI-Dokumentation (drf-spectacular).
        from apps.core import openapi  # noqa: F401

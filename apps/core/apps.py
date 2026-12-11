from django.apps import AppConfig


class CoreConfig(AppConfig):
    # Full path: the app lives inside the apps/ package, so not just 'core'.
    # Without it Django cannot find the module and raises ModuleNotFoundError.
    name = 'apps.core'

    def ready(self):
        # The import registers the JWT extension for the OpenAPI documentation (drf-spectacular).
        from apps.core import openapi  # noqa: F401

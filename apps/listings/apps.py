from django.apps import AppConfig


class ListingsConfig(AppConfig):
    # Full path: the app lives inside the apps/ package, so not just 'listings'.
    # Without it Django cannot find the module and raises ModuleNotFoundError.
    name = 'apps.listings'

from django.apps import AppConfig


class ReviewsConfig(AppConfig):
    # Full path: the app lives inside the apps/ package, so not just 'reviews'.
    # Without it Django cannot find the module and raises ModuleNotFoundError.
    name = 'apps.reviews'

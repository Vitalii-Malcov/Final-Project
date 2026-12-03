from django.apps import AppConfig


class BookingsConfig(AppConfig):
    # Full path: the app lives inside the apps/ package, so not just 'bookings'.
    # Without it Django cannot find the module and raises ModuleNotFoundError.
    name = 'apps.bookings'

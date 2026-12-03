from django.apps import AppConfig


class UsersConfig(AppConfig):
    # Full path: the app lives inside the apps/ package, so not just 'users'.
    # Without it Django cannot find the module and raises ModuleNotFoundError.
    name = 'apps.users'

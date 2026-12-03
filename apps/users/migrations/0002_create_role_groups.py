from django.apps import apps as global_apps
from django.contrib.auth.management import create_permissions
from django.db import migrations

# Role -> which standard model permissions it gives ('app.action_model').
# The values are copied into the migration on purpose: the migration must stay forever
# as it was applied, even if the project later changes its constants.
ROLE_PERMISSIONS = {
    'landlord': [
        'listings.add_listing',
        'listings.change_listing',
        'listings.delete_listing',
        'bookings.change_booking',  # confirm / reject a request
    ],
    'tenant': [
        'bookings.add_booking',
        'reviews.add_review',
    ],
}


def ensure_permissions(apps):
    """Creates model permissions for our apps RIGHT NOW.

    Why. Normally permissions are created by the post_migrate signal, but it fires
    AFTER all migrations. On a clean database (Docker, tests) at the moment of our migration the table
    auth_permission for listings/bookings/reviews is still empty, and there would be nothing to give to the groups.

    Why not a post_migrate handler instead of the migration: then the groups would appear
    not at the migrate step but "later", and the next migration (moving old roles into groups)
    would not find them. The migration does everything in order and deterministically.
    There will be no repeated creation: create_permissions skips existing permissions,
    so the regular post_migrate after us duplicates nothing.
    """
    for app_label in ('listings', 'bookings', 'reviews'):
        app_config = global_apps.get_app_config(app_label)
        # In a migration the real app_config may have models_module=None (it
        # is set by loading models.py during a regular start); create_permissions without
        # it exits immediately. We set the flag temporarily and put it back.
        previous = app_config.models_module
        app_config.models_module = previous or True
        try:
            create_permissions(app_config, apps=apps, verbosity=0)
        finally:
            app_config.models_module = previous


def create_groups(apps, schema_editor):
    ensure_permissions(apps)
    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')

    for name, perms in ROLE_PERMISSIONS.items():
        group, _ = Group.objects.get_or_create(name=name)
        for dotted in perms:
            app_label, codename = dotted.split('.')
            group.permissions.add(
                Permission.objects.get(content_type__app_label=app_label, codename=codename)
            )


def delete_groups(apps, schema_editor):
    apps.get_model('auth', 'Group').objects.filter(name__in=ROLE_PERMISSIONS).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('auth', '0012_alter_user_first_name_max_length'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('users', '0001_initial'),
        # The models whose permissions we grant must already exist in the migration state.
        ('listings', '0002_initial'),
        ('bookings', '0003_initial'),
        ('reviews', '0002_initial'),
    ]

    operations = [migrations.RunPython(create_groups, delete_groups)]

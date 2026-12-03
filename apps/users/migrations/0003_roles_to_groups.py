from django.db import migrations


def role_to_group(apps, schema_editor):
    """The old role field -> membership in the group with the same name."""
    User = apps.get_model('users', 'User')
    Group = apps.get_model('auth', 'Group')
    for role in ('tenant', 'landlord'):
        group = Group.objects.get(name=role)
        # Through the intermediate table with a single INSERT, not per user.
        group.user_set.add(*User.objects.filter(role=role))


def group_to_role(apps, schema_editor):
    """Rollback: whoever has the landlord group gets role='landlord', the others 'tenant'.
    If there were both roles, the old schema can store only one: landlord wins."""
    User = apps.get_model('users', 'User')
    Group = apps.get_model('auth', 'Group')
    # list(): MySQL does not allow UPDATE of a table with a subquery to the same table (error 1093),
    # so we read the landlords' ids beforehand, in a separate query.
    landlords = list(Group.objects.get(name='landlord').user_set.values_list('pk', flat=True))
    User.objects.filter(pk__in=landlords).update(role='landlord')
    User.objects.exclude(pk__in=landlords).update(role='tenant')


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0002_create_role_groups'),
    ]

    operations = [migrations.RunPython(role_to_group, group_to_role)]

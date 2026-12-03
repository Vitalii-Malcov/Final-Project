from django.db import migrations


class Migration(migrations.Migration):
    """We remove the role field in a separate migration: the data has already been moved to groups (0003).
    If something goes wrong, the field can still be restored by rolling back exactly this step."""

    dependencies = [
        ('users', '0003_roles_to_groups'),
    ]

    operations = [migrations.RemoveField(model_name='user', name='role')]

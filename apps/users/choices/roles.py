from django.db import models


class Role(models.TextChoices):
    """Names of the role groups.

    A role in the project is a standard django.contrib.auth.models.Group with such a name.
    Here we store ONLY the names (constants), and the permissions are granted to the groups by the migration
    users/0002_create_role_groups. A user can be a member of both groups at once.

    TextChoices is convenient because the list of allowed values (Role.values) and the labels
    (Role.choices) live in one place: they are used by serializers and the admin.
    """

    # The labels must differ from CancelledBy (apps/bookings/choices/statuses.py): drf-spectacular
    # identifies an enum by its (value, label) pairs, and two identical sets would make
    # ENUM_NAME_OVERRIDES ambiguous (RoleEnum vs CancelledByEnum).
    TENANT = 'tenant', 'Tenant (renter)'
    LANDLORD = 'landlord', 'Landlord (owner)'

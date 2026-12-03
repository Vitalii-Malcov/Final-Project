from django.contrib.auth.models import AbstractBaseUser, Group, PermissionsMixin
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import UUIDv7Model
from apps.users.choices.roles import Role
from apps.users.managers import UserManager


class User(UUIDv7Model, AbstractBaseUser, PermissionsMixin):
    """A system user.

    Roles (tenant / landlord) are Django groups (the groups field from PermissionsMixin),
    not a separate field: this way one person can be both a tenant and a landlord,
    and permissions are set by standard permissions on the groups.

    Inheritance:
      * UUIDv7Model      — primary key UUID v7;
      * AbstractBaseUser — password (hash), last_login, set_password/check_password, but without
                           extra fields (unlike AbstractUser with its username);
      * PermissionsMixin — is_superuser, groups, user_permissions for the admin.
    """

    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    # unique=True creates a unique index: it also speeds up the lookup at login.
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=32, blank=True)

    is_staff = models.BooleanField(default=False)   # whether to let into the admin
    is_active = models.BooleanField(default=True)   # False = "deleted" without losing the booking history
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = 'email'  # we log in by this field
    # What createsuperuser will ask for besides email and password.
    REQUIRED_FIELDS = ['first_name', 'last_name']

    class Meta:
        db_table = 'users'
        constraints = [
            # Email is the login; an empty string would pass UNIQUE once and create a "nameless" account.
            models.CheckConstraint(condition=~Q(email=''), name='user_email_not_empty'),
        ]

    def __str__(self):
        return self.email

    def clean(self):
        # Нормализация email в форме админки: Model.full_clean вызывает clean() ДО проверки
        # уникальности, поэтому Bob@x.com сравнивается с уже сохранённым bob@x.com.
        super().clean()
        self.email = (self.email or '').lower()

    def save(self, *args, **kwargs):
        # Последний рубеж: какой бы путь ни создавал пользователя (API, менеджер, админка,
        # shell), в базу email попадает только в нижнем регистре.
        if self.email:
            self.email = self.email.lower()
        super().save(*args, **kwargs)

    @property
    def roles(self):
        """Role names of the user, e.g. ['landlord', 'tenant'].

        We take only the role groups: an administrator may create other groups too,
        they are not needed in the API. groups.all() uses prefetch_related if it was applied
        (so in the admin the user list does not make a query per row).
        """
        return sorted(g.name for g in self.groups.all() if g.name in Role.values)

    def add_roles(self, *names):
        """Add roles (idempotent: adding again changes nothing).

        The group must exist: the migration created it. If the group is missing, it is a setup
        error, not a user error, so get() fails loudly instead of silently
        giving the user a role without permissions.
        """
        self.groups.add(*(Group.objects.get(name=name) for name in names))

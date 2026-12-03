from django.contrib.auth.base_user import BaseUserManager


class UserManager(BaseUserManager):
    """The manager is needed because the standard create_user expects a username, and we log in by email."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError('Email обязателен.')
        # We lower-case the whole email: otherwise Bob@x.com and bob@x.com
        # would be two different accounts. (normalize_email lowers only the domain.)
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        # set_password stores a hash (PBKDF2), not the password itself. Writing password=... into
        # the model directly is not allowed: the password would land in the DB as plain text.
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)       # access to the admin
        extra_fields.setdefault('is_superuser', True)   # all permissions without explicit granting
        if not extra_fields['is_staff'] or not extra_fields['is_superuser']:
            raise ValueError('У суперпользователя is_staff и is_superuser должны быть True.')
        return self._create_user(email, password, **extra_fields)

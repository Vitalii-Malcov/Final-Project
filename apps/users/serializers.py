from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from apps.users.choices.roles import Role
from apps.users.models import User


class UserSerializer(serializers.ModelSerializer):
    """Public representation of a user. There is no password here, on principle."""

    class Meta:
        model = User
        fields = ('id', 'first_name', 'last_name', 'email', 'phone', 'roles', 'date_joined')
        read_only_fields = fields  # this serializer only returns data
        # help_text: only a description for the OpenAPI documentation, it does not change behavior.
        extra_kwargs = {
            'id': {'help_text': 'User ID (UUID).'},
            'first_name': {'help_text': 'First name.'},
            'last_name': {'help_text': 'Last name.'},
            'email': {'help_text': 'Email address. Unique and stored in lower case.'},
            'phone': {'help_text': 'Phone number (optional).'},
            'date_joined': {'help_text': 'Registration date and time.'},
        }

    # roles is a model property (a list of role group names). An explicit field is needed because
    # ModelSerializer does not pick up such a property by itself.
    roles = serializers.ListField(
        child=serializers.CharField(), read_only=True,
        help_text='Roles of the user: `tenant` and/or `landlord`.',
    )


class RegisterSerializer(serializers.ModelSerializer):
    # write_only: we accept the password but never return it in the response.
    password = serializers.CharField(
        write_only=True, style={'input_type': 'password'},
        help_text='Password. Must pass the Django password validators.',
    )
    re_password = serializers.CharField(
        write_only=True, style={'input_type': 'password'},
        help_text='Repeat the password. Must be equal to `password`.',
    )

    # List of roles: by default only tenant; both are possible. An empty list is an error:
    # a user without roles can do nothing. An extra/unknown name -> 400.
    roles = serializers.ListField(
        child=serializers.ChoiceField(choices=Role.choices),
        allow_empty=False, default=lambda: [Role.TENANT],  # callable: a new list every time
        help_text='Roles to create the account with. Defaults to `["tenant"]`.',
    )

    class Meta:
        model = User
        fields = ('id', 'first_name', 'last_name', 'email', 'phone', 'roles',
                  'password', 're_password')
        read_only_fields = ('id',)
        extra_kwargs = {
            'id': {'help_text': 'User ID (UUID).'},
            'first_name': {'required': True, 'allow_blank': False, 'help_text': 'First name.'},
            'last_name': {'required': True, 'allow_blank': False, 'help_text': 'Last name.'},
            'phone': {'help_text': 'Phone number (optional).'},
            # The standard UniqueValidator is case-sensitive and would fire
            # before our lower(); we check uniqueness ourselves in validate_email.
            'email': {'validators': [], 'help_text': 'Email address. Unique, case-insensitive.'},
        }

    def validate_email(self, value):
        value = value.lower()  # Bob@x.com and bob@x.com are the same account
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return value

    def validate(self, attrs):
        if attrs['password'] != attrs['re_password']:
            raise serializers.ValidationError({'re_password': 'Passwords do not match.'})

        # We check the password with the validators from settings (length, "not too simple",
        # not only digits, not similar to email/name). We pass the User object so that
        # the "password is similar to personal data" check fires.
        candidate = User(
            email=attrs.get('email'),
            first_name=attrs.get('first_name', ''),
            last_name=attrs.get('last_name', ''),
        )
        try:
            validate_password(attrs['password'], user=candidate)
        except DjangoValidationError as exc:  # convert to the DRF error format -> 400
            raise serializers.ValidationError({'password': list(exc.messages)})
        return attrs

    def create(self, validated_data):
        validated_data.pop('re_password')
        roles = list(dict.fromkeys(validated_data.pop('roles')))  # remove repeats, keep the order
        # create_user, not User.objects.create: only it hashes the password via set_password.
        # The user and their roles are created atomically: if the group is suddenly missing, no
        # account without roles remains that could not be created again (the email is already taken).
        try:
            with transaction.atomic():
                user = User.objects.create_user(**validated_data)
                user.add_roles(*roles)
        except IntegrityError:
            # Race: two requests passed validate_email at the same time, and the second one hit UNIQUE.
            # atomic() has already rolled the transaction back and the connection is usable. The check after the rollback
            # tells an email duplicate from any other DB error: we do not mask other IntegrityErrors.
            if User.objects.filter(email__iexact=validated_data['email']).exists():
                raise serializers.ValidationError({'email': ['A user with this email already exists.']})
            raise
        return user


class LoginSerializer(TokenObtainPairSerializer):
    """Login by email + password. Returns access, refresh and the user data."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        # Roles in the token payload: the frontend can show the right interface immediately.
        # Permissions are still checked against the DB (see core/permissions.py), not this field.
        # A snapshot at the time of issue: after a role is added the token must be refreshed.
        token['roles'] = user.roles
        return token

    def validate(self, attrs):
        # The email in the DB is lower case; we convert the login to it too.
        attrs[self.username_field] = attrs[self.username_field].lower()
        data = super().validate(attrs)  # password check + generation of access/refresh
        data['user'] = UserSerializer(self.user).data
        return data


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField(help_text='The refresh token to blacklist.')


class AddRoleSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices, help_text='Role to add: `tenant` or `landlord`.')

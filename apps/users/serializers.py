from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from apps.users.choices.roles import Role
from apps.users.models import User


class UserSerializer(serializers.ModelSerializer):
    """Публичное представление пользователя. Пароля здесь нет принципиально."""

    class Meta:
        model = User
        fields = ('id', 'first_name', 'last_name', 'email', 'phone', 'roles', 'date_joined')
        read_only_fields = fields  # этим сериализатором только отдаём данные
        # help_text: nur Beschreibung für die OpenAPI-Dokumentation, ändert kein Verhalten.
        extra_kwargs = {
            'id': {'help_text': 'User ID (UUID).'},
            'first_name': {'help_text': 'First name.'},
            'last_name': {'help_text': 'Last name.'},
            'email': {'help_text': 'Email address. Unique and stored in lower case.'},
            'phone': {'help_text': 'Phone number (optional).'},
            'date_joined': {'help_text': 'Registration date and time.'},
        }

    # roles — свойство модели (список имён групп-ролей). Явное поле нужно, потому что
    # ModelSerializer сам такое свойство не подхватит.
    roles = serializers.ListField(
        child=serializers.CharField(), read_only=True,
        help_text='Roles of the user: `tenant` and/or `landlord`.',
    )


class RegisterSerializer(serializers.ModelSerializer):
    # write_only: пароль принимаем, но никогда не возвращаем в ответе.
    password = serializers.CharField(
        write_only=True, style={'input_type': 'password'},
        help_text='Password. Must pass the Django password validators.',
    )
    re_password = serializers.CharField(
        write_only=True, style={'input_type': 'password'},
        help_text='Repeat the password. Must be equal to `password`.',
    )

    # Список ролей: по умолчанию только арендатор; можно обе. Пустой список — ошибка:
    # пользователь без ролей ничего не сможет сделать. Лишнее/неизвестное имя -> 400.
    roles = serializers.ListField(
        child=serializers.ChoiceField(choices=Role.choices),
        allow_empty=False, default=lambda: [Role.TENANT],  # callable: каждый раз новый список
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
            # Стандартный UniqueValidator чувствителен к регистру и сработал бы
            # до нашего lower(); уникальность проверяем сами в validate_email.
            'email': {'validators': [], 'help_text': 'Email address. Unique, case-insensitive.'},
        }

    def validate_email(self, value):
        value = value.lower()  # Bob@x.com и bob@x.com — один и тот же аккаунт
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return value

    def validate(self, attrs):
        if attrs['password'] != attrs['re_password']:
            raise serializers.ValidationError({'re_password': 'Passwords do not match.'})

        # Проверяем пароль валидаторами из settings (длина, "не слишком простой",
        # не только цифры, не похож на email/имя). Объект User передаём, чтобы
        # сработала проверка «пароль похож на личные данные».
        candidate = User(
            email=attrs.get('email'),
            first_name=attrs.get('first_name', ''),
            last_name=attrs.get('last_name', ''),
        )
        try:
            validate_password(attrs['password'], user=candidate)
        except DjangoValidationError as exc:  # переводим в формат ошибок DRF -> 400
            raise serializers.ValidationError({'password': list(exc.messages)})
        return attrs

    def create(self, validated_data):
        validated_data.pop('re_password')
        roles = list(dict.fromkeys(validated_data.pop('roles')))  # убираем повторы, порядок сохраняем
        # create_user, а не User.objects.create: только он хеширует пароль через set_password.
        # Пользователь и его роли создаются атомарно: если группы вдруг нет, не останется
        # аккаунта без ролей, который нельзя будет создать повторно (email уже занят).
        with transaction.atomic():
            user = User.objects.create_user(**validated_data)
            user.add_roles(*roles)
        return user


class LoginSerializer(TokenObtainPairSerializer):
    """Вход по email + пароль. Возвращает access, refresh и данные пользователя."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        # Роли в payload токена: фронтенд может сразу показать нужный интерфейс.
        # Права при этом проверяются по БД (см. core/permissions.py), не по этому полю.
        # Снимок на момент выдачи: после добавления роли надо обновить токен.
        token['roles'] = user.roles
        return token

    def validate(self, attrs):
        # Email в базе в нижнем регистре; приводим и вход к нему.
        attrs[self.username_field] = attrs[self.username_field].lower()
        data = super().validate(attrs)  # проверка пароля + генерация access/refresh
        data['user'] = UserSerializer(self.user).data
        return data


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField(help_text='The refresh token to blacklist.')


class AddRoleSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices, help_text='Role to add: `tenant` or `landlord`.')

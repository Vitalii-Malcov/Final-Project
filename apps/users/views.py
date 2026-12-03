from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import CreateAPIView, RetrieveAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.core.openapi import (
    ERR_UNAUTHORIZED,
    TAG_AUTH,
    TAG_USERS,
    ErrorDetailSerializer,
    TokenPairResponseSerializer,
    TokenRefreshSerializer,
    TokenRefreshResponseSerializer,
    validation_error,
)
from apps.users.serializers import (
    AddRoleSerializer,
    LoginSerializer,
    LogoutSerializer,
    RegisterSerializer,
    UserSerializer,
)

# ВАЖНО про AllowAny. В settings по умолчанию стоит IsAuthenticated. Middleware
# пропускает register/login/refresh без токена, но DRF — это второй, независимый
# уровень: без явного AllowAny он вернул бы 401 и здесь. Поэтому на публичных
# view permission_classes указан явно.


@extend_schema_view(post=extend_schema(
    tags=[TAG_AUTH],
    summary='Register a new user',
    description=(
        'Creates an account. No token is needed. `roles` is optional and defaults to `["tenant"]`; '
        'send `["tenant", "landlord"]` to get both roles. The email is case-insensitive and must be unique. '
        'The password is checked against the Django password validators (length, not too common, '
        'not only digits, not similar to your name or email).'
    ),
    auth=[],
    examples=[OpenApiExample(
        'Register a tenant and landlord',
        value={'first_name': 'Anna', 'last_name': 'Schmidt', 'email': 'anna@example.com', 'phone': '+4915112345678',
               'roles': ['tenant', 'landlord'], 'password': 'S3cure-Passw0rd!', 're_password': 'S3cure-Passw0rd!'},
        request_only=True,
    )],
    responses={
        201: RegisterSerializer,
        400: validation_error({'email': ['A user with this email already exists.']}),
    },
))
class RegisterView(CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    authentication_classes = []  # токен не нужен; битый токен в заголовке не должен мешать регистрации


@extend_schema_view(post=extend_schema(
    tags=[TAG_AUTH],
    summary='Sign in',
    description=(
        'Exchanges email and password for a JWT token pair. Use the `access` token in the '
        '**Authorize** dialog. The `access` token expires after 30 minutes, the `refresh` token after 7 days. '
        'The email is case-insensitive.'
    ),
    auth=[],
    examples=[OpenApiExample('Sign in', value={'email': 'anna@example.com', 'password': 'S3cure-Passw0rd!'},
                             request_only=True)],
    responses={
        200: TokenPairResponseSerializer,
        400: validation_error({'password': ['This field is required.']}),
        401: OpenApiResponse(
            response=ErrorDetailSerializer,
            description='Wrong email or password, or the account is inactive.',
            examples=[OpenApiExample(
                'Wrong credentials',
                value={'detail': 'No active account found with the given credentials'}, response_only=True)],
        ),
    },
))
class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer
    permission_classes = [AllowAny]
    authentication_classes = []


@extend_schema_view(post=extend_schema(
    tags=[TAG_AUTH],
    summary='Refresh the access token',
    description=(
        'Exchanges a valid refresh token for a new access token **and a new refresh token**. '
        'The submitted refresh token is blacklisted (token rotation), so always store the new one.'
    ),
    auth=[],
    request=TokenRefreshSerializer,
    responses={
        200: TokenRefreshResponseSerializer,
        400: validation_error({'refresh': ['This field is required.']}),
        401: OpenApiResponse(
            response=ErrorDetailSerializer,
            description='The refresh token is invalid, expired or already blacklisted.',
            examples=[OpenApiExample(
                'Invalid token',
                value={'detail': 'Token is blacklisted', 'code': 'token_not_valid'}, response_only=True)],
        ),
    },
))
class RefreshView(TokenRefreshView):
    permission_classes = [AllowAny]
    authentication_classes = []


@extend_schema_view(post=extend_schema(
    tags=[TAG_AUTH],
    summary='Sign out',
    description=(
        'Puts the given refresh token on the blacklist, so no new access tokens can be created with it. '
        'The current access token stays valid until it expires (max. 30 minutes). '
        'Requires the access token of the same user.'
    ),
    request=LogoutSerializer,
    responses={
        204: OpenApiResponse(description='Signed out. No content.'),
        400: validation_error({'refresh': ['Token is invalid or expired.']}),
        401: ERR_UNAUTHORIZED,
        403: OpenApiResponse(
            response=ErrorDetailSerializer,
            description='The refresh token belongs to another user.',
            examples=[OpenApiExample(
                'Foreign token', value={'detail': 'This token does not belong to you.'}, response_only=True)],
        ),
    },
))
class LogoutView(APIView):
    """Выход = занести refresh-токен в чёрный список.

    Access-токен отозвать нельзя (он самодостаточен и живёт 30 минут), но без
    refresh новый access получить уже не удастся.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            token = RefreshToken(serializer.validated_data['refresh'])
        except TokenError:  # просрочен, подделан или уже в чёрном списке
            return Response({'refresh': ['Token is invalid or expired.']},
                            status=status.HTTP_400_BAD_REQUEST)

        # Нельзя разлогинить чужую сессию, зная чужой refresh-токен.
        if str(token['user_id']) != str(request.user.id):
            return Response({'detail': 'This token does not belong to you.'},
                            status=status.HTTP_403_FORBIDDEN)

        token.blacklist()
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(get=extend_schema(
    tags=[TAG_USERS],
    summary='Get my profile',
    description='Returns the profile and roles of the user who owns the access token.',
    responses={200: UserSerializer, 401: ERR_UNAUTHORIZED},
))
class MeView(RetrieveAPIView):
    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        # Пользователь уже определён по токену; id в URL не нужен.
        return self.request.user


@extend_schema_view(post=extend_schema(
    tags=[TAG_USERS],
    summary='Add a role to myself',
    description=(
        'Adds the `tenant` or `landlord` role to the current user. The call is idempotent: repeating it '
        'is safe and also returns 200. Roles cannot be removed. The `roles` claim inside an already '
        'issued token does not change, but permissions take effect immediately.'
    ),
    request=AddRoleSerializer,
    examples=[OpenApiExample('Become a landlord', value={'role': 'landlord'}, request_only=True)],
    responses={
        200: UserSerializer,
        400: validation_error({'role': ['"admin" is not a valid choice.']}),
        401: ERR_UNAUTHORIZED,
    },
))
class MyRolesView(APIView):
    """POST auth/me/roles/ {"role": "landlord"} — добавить себе роль.

    Идемпотентно: повторный запрос ничего не ломает и тоже отвечает 200.
    Роль можно только ДОБАВИТЬ себе (себе, не другому: пользователь берётся из токена).
    Удаления ролей нет — его в задании нет.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = AddRoleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request.user.add_roles(serializer.validated_data['role'])
        # Перечитываем пользователя: на объекте из запроса мог остаться кэш групп/прав.
        user = type(request.user).objects.prefetch_related('groups').get(pk=request.user.pk)
        return Response(UserSerializer(user).data)

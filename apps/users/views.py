from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import CreateAPIView, RetrieveAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.core.openapi import (
    ERR_UNAUTHORIZED,
    TAG_AUTH,
    TAG_USERS,
    ERR_THROTTLED,
    ErrorDetailSerializer,
    TokenPairResponseSerializer,
    TokenRefreshSerializer,
    TokenRefreshResponseSerializer,
    validation_error,
)
from apps.users.throttling import LoginEmailThrottle
from apps.users.serializers import (
    AddRoleSerializer,
    LoginSerializer,
    LogoutSerializer,
    RegisterSerializer,
    UserSerializer,
)

# IMPORTANT about AllowAny. In settings IsAuthenticated is the default. The middleware
# lets register/login/refresh through without a token, but DRF is a second, independent
# level: without an explicit AllowAny it would return 401 here too. So on public
# views permission_classes is set explicitly.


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
        429: ERR_THROTTLED,
    },
))
class RegisterView(CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    authentication_classes = []  # no token needed; a broken token in the header must not interfere with registration
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'register'


@extend_schema_view(post=extend_schema(
    tags=[TAG_AUTH],
    summary='Sign in',
    description=(
        'Exchanges email and password for a JWT token pair. Use the `access` token in the '
        '**Authorize** dialog. The `access` token expires after 30 minutes, the `refresh` token after 7 days. '
        'The email is case-insensitive. Rate limited per email address and per IP: too many attempts give 429 '
        'with a `Retry-After` header.'
    ),
    auth=[],
    examples=[OpenApiExample('Sign in', value={'email': 'anna@example.com', 'password': 'S3cure-Passw0rd!'},
                             request_only=True)],
    responses={
        200: TokenPairResponseSerializer,
        400: validation_error({'password': ['This field is required.']}),
        429: ERR_THROTTLED,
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
    # Two independent limits: per email (guessing one account's password) and per IP (guessing many accounts).
    throttle_classes = [LoginEmailThrottle, ScopedRateThrottle]
    throttle_scope = 'login_ip'


@extend_schema_view(post=extend_schema(
    tags=[TAG_AUTH],
    summary='Refresh the access token',
    description=(
        'Exchanges a valid refresh token for a new access token **and a new refresh token**. '
        'The submitted refresh token is blacklisted (token rotation), so always store the new one. '
        'Rate limited per IP: too many requests give 429.'
    ),
    auth=[],
    request=TokenRefreshSerializer,
    responses={
        200: TokenRefreshResponseSerializer,
        400: validation_error({'refresh': ['This field is required.']}),
        429: ERR_THROTTLED,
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
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'refresh'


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
    """Logout = put the refresh token on the blacklist.

    An access token cannot be revoked (it is self-contained and lives 30 minutes), but without
    a refresh token a new access cannot be obtained anymore.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            token = RefreshToken(serializer.validated_data['refresh'])
        except TokenError:  # expired, forged or already blacklisted
            return Response({'refresh': ['Token is invalid or expired.']},
                            status=status.HTTP_400_BAD_REQUEST)

        # We cannot log out someone else's session by knowing someone else's refresh token.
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
        # The user is already determined by the token; no id in the URL is needed.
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
    """POST auth/me/roles/ {"role": "landlord"} — add a role to yourself.

    Idempotent: a repeated request breaks nothing and also answers 200.
    A role can only be ADDED to yourself (to yourself, not to another: the user is taken from the token).
    There is no role removal: the assignment does not have it.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = AddRoleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request.user.add_roles(serializer.validated_data['role'])
        # Re-read the user: the object from the request may have a stale cache of groups/permissions.
        user = type(request.user).objects.prefetch_related('groups').get(pk=request.user.pk)
        return Response(UserSerializer(user).data)

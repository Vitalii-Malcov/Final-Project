"""Shared building blocks for the OpenAPI documentation (drf-spectacular).

Everything that several views need lives here: tags, error responses, query parameters,
documentation-only serializers and the JWT security scheme entry. The actual
description of each endpoint sits directly on the views (@extend_schema_view).
The documentation itself is deliberately in English, because API users read it.
"""
import re

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse
from rest_framework import serializers

from apps.listings.choices.housing_types import HousingType
from apps.listings.serializers.search_serializers import ORDERING_CHOICES, DEFAULT_ORDERING
from apps.users.serializers import UserSerializer

# --- Tags (groups in Swagger UI and ReDoc) -----------------------------------
TAG_AUTH = 'Authentication'
TAG_USERS = 'Users'
TAG_LISTINGS = 'Listings'
TAG_SEARCH = 'Search'
TAG_BOOKINGS = 'Bookings'
TAG_REVIEWS = 'Reviews'

# The descriptions of the tags are in SPECTACULAR_SETTINGS (config/settings.py).


# --- JWT scheme for the "Authorize" button -------------------------------------
class JWTAuthenticationScheme(OpenApiAuthenticationExtension):
    """Describes the bearer JWT (SimpleJWT) in the schema, so that Swagger UI shows "Authorize".

    priority=1 overrides the built-in extension of drf-spectacular and allows
    a custom help text.
    """

    target_class = 'rest_framework_simplejwt.authentication.JWTAuthentication'
    name = 'jwtAuth'
    priority = 1

    def get_security_definition(self, auto_schema):
        return {
            'type': 'http',
            'scheme': 'bearer',
            'bearerFormat': 'JWT',
            'description': (
                'JWT access token. Get it from `POST /api/v1/auth/login/` and paste **only the token** '
                'into the field below (Swagger adds the `Bearer ` prefix itself). '
                'The access token is valid for 30 minutes; renew it with `POST /api/v1/auth/refresh/`.'
            ),
        }


# --- Error responses ----------------------------------------------------------
class ErrorDetailSerializer(serializers.Serializer):
    """Standard error body."""

    detail = serializers.CharField(help_text='Human-readable error message.')


def _error(description, message):
    return OpenApiResponse(
        response=ErrorDetailSerializer,
        description=description,
        examples=[OpenApiExample('Error', value={'detail': message}, response_only=True)],
    )


ERR_UNAUTHORIZED = _error(
    'Missing, invalid or expired access token.',
    'Authentication credentials were not provided.',
)
ERR_FORBIDDEN = _error(
    'The authenticated user is not allowed to perform this action (wrong role or not the owner).',
    'You do not have permission to perform this action.',
)
ERR_NOT_FOUND = _error(
    'The object does not exist or is not visible to the current user.',
    'Not found.',
)
ERR_CONFLICT = _error(
    'The request conflicts with the current state of the object.',
    'The listing is already booked for these dates.',
)
ERR_THROTTLED = OpenApiResponse(
    response=ErrorDetailSerializer,
    description=('Too many requests (rate limit). The `Retry-After` response header holds the number of seconds '
                 'to wait before the next try.'),
    examples=[OpenApiExample(
        'Throttled', value={'detail': 'Request was throttled. Expected available in 42 seconds.'},
        response_only=True)],
)


def validation_error(example):
    """400 response: field name -> list of error messages (the standard DRF format)."""
    return OpenApiResponse(
        response=OpenApiTypes.OBJECT,
        description='Validation error. The body maps field names to lists of error messages.',
        examples=[OpenApiExample('Validation error', value=example, response_only=True)],
    )


# --- Documentation-only serializers (only for responses that do not come from models) ---
class TokenPairResponseSerializer(serializers.Serializer):
    """Login response: the token pair and the signed-in user."""

    access = serializers.CharField(help_text='Short-lived access token (30 minutes). Send it as `Bearer <token>`.')
    refresh = serializers.CharField(help_text='Refresh token (7 days). Use it to get a new access token.')
    user = UserSerializer(help_text='The signed-in user.')


class TokenRefreshSerializer(serializers.Serializer):
    """Refresh request."""

    refresh = serializers.CharField(help_text='A valid, not yet used refresh token.')


class TokenRefreshResponseSerializer(serializers.Serializer):
    """Refresh response. Refresh tokens are rotated: the old one is blacklisted."""

    access = serializers.CharField(help_text='New access token.')
    refresh = serializers.CharField(help_text='New refresh token. The previous one can no longer be used.')


# --- Path parameters -------------------------------------------------------------
LISTING_ID = OpenApiParameter('id', OpenApiTypes.UUID, OpenApiParameter.PATH, description='Listing ID (UUID).')
BOOKING_ID = OpenApiParameter('id', OpenApiTypes.UUID, OpenApiParameter.PATH, description='Booking ID (UUID).')
REVIEW_LISTING_ID = OpenApiParameter(
    'listing_id', OpenApiTypes.UUID, OpenApiParameter.PATH, description='ID (UUID) of the reviewed listing.',
)

# --- Query parameters: filters, search and ordering of the listing list ---------------
LISTING_FILTER_PARAMETERS = [
    OpenApiParameter(
        'search', OpenApiTypes.STR, description=(
            'Keyword search (max. 100 characters). Words are separated by spaces; '
            '**every** word must appear in the title **or** the description (case-insensitive). '
            'Example: `flat balcony`. The city is not searched, use the `city` filter for it.'),
        examples=[OpenApiExample('Two keywords', value='flat balcony')],
    ),
    OpenApiParameter('price_min', OpenApiTypes.DECIMAL, description='Minimum price per night (inclusive, >= 0).'),
    OpenApiParameter('price_max', OpenApiTypes.DECIMAL, description='Maximum price per night (inclusive, >= 0). '
                                                                    'Must not be less than `price_min`.'),
    OpenApiParameter('city', OpenApiTypes.STR, description='Exact city name, case-insensitive (`berlin` = `Berlin`).'),
    OpenApiParameter('district', OpenApiTypes.STR, description='Exact district name, case-insensitive.'),
    OpenApiParameter('rooms_min', OpenApiTypes.INT, description='Minimum number of rooms (1-50).'),
    OpenApiParameter('rooms_max', OpenApiTypes.INT, description='Maximum number of rooms (1-50). '
                                                                'Must not be less than `rooms_min`.'),
    OpenApiParameter(
        'housing_type', OpenApiTypes.STR, description=(
            'Comma-separated housing types. Allowed values: ' + ', '.join(f'`{v}`' for v in HousingType.values)
            + '. Example: `apartment,house`.'),
        examples=[OpenApiExample('Two types', value='apartment,house')],
    ),
    OpenApiParameter(
        'ordering', OpenApiTypes.STR, enum=ORDERING_CHOICES, default=DEFAULT_ORDERING, description=(
            'Sort order. A leading `-` means descending. `views`, `reviews` and `rating` sort by '
            'view count, number of reviews and average rating; listings without reviews always come last '
            'when sorting by `rating`.'),
    ),
]

LISTING_FILTER_NAMES = [parameter.name for parameter in LISTING_FILTER_PARAMETERS]

# --- Descriptions of the components (docstrings in the code may not be in English) ------
# Component name -> English description. It is applied in the hook below.
COMPONENT_DESCRIPTIONS = {
    'User': 'Public representation of a user. The password is never returned.',
    'Register': 'Sign-up data.',
    'RegisterRequest': 'Sign-up data.',
    'Owner': 'Short public data of a user (no email or phone).',
    'Listing': 'A rental listing as shown in lists and detail views, including statistics.',
    'ListingWriteRequest': 'Fields a landlord can set when creating or updating a listing.',
    'PatchedListingWriteRequest': 'Fields a landlord can change in a partial update.',
    'ListingWrite': 'Fields a landlord can set when creating or updating a listing.',
    'ListingToggleStatusRequest': 'Optional body for toggling the listing status.',
    'PatchedListingToggleStatusRequest': 'Optional body for toggling the listing status.',
    'Booking': 'A booking request with its listing, tenant and price details.',
    'BookingListing': 'Short listing data inside a booking.',
    'BookingCreateRequest': 'Data needed to request a booking.',
    'BookingCreate': 'Data needed to request a booking.',
    'Review': 'A public review of a listing. The author is shown without email or phone.',
    'ReviewCreateRequest': 'Rating and comment of a new review.',
    'ReviewCreate': 'Rating and comment of a new review.',
    'SearchQuery': 'One entry of the current user search history.',
    'PopularSearch': 'A search keyword and the number of different users who searched for it.',
    'AddRoleRequest': 'The role to add to the current user.',
    'LogoutRequest': 'The refresh token to blacklist.',
}

# Fields that SimpleJWT creates dynamically and that therefore have no help_text.
PROPERTY_DESCRIPTIONS = {
    'LoginRequest': {
        'email': 'Email address of the account (case-insensitive).',
        'password': 'Account password.',
    },
}

_CYRILLIC = re.compile('[Ѐ-ӿ]')


def english_only_descriptions(result, generator, request, public):
    """Postprocessing hook: replaces non-English component descriptions.

    Serializer docstrings are internal comments and may not be in English. For the
    public documentation the description is taken from COMPONENT_DESCRIPTIONS;
    components without an entry lose a non-English description entirely.
    """
    for name, component in result.get('components', {}).get('schemas', {}).items():
        description = component.get('description', '')
        if name in COMPONENT_DESCRIPTIONS:
            component['description'] = COMPONENT_DESCRIPTIONS[name]
        elif _CYRILLIC.search(description):
            component.pop('description', None)
        for field, text in PROPERTY_DESCRIPTIONS.get(name, {}).items():
            component.get('properties', {}).get(field, {})['description'] = text
    return result

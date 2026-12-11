from functools import cached_property

from django.db import transaction
from django.db.models import ProtectedError, Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import (
    GenericAPIView,
    ListAPIView,
    ListCreateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.core.openapi import (
    ERR_FORBIDDEN,
    ERR_NOT_FOUND,
    ERR_UNAUTHORIZED,
    LISTING_FILTER_PARAMETERS,
    LISTING_ID,
    TAG_LISTINGS,
    ErrorDetailSerializer,
    validation_error,
)
from apps.core.permissions import IsLandlord, IsLandlordOrReadOnly, IsOwnerOrReadOnly
from apps.listings.models import Listing, ListingView, SearchQuery
from apps.listings.serializers import (
    ListingFilterSerializer,
    ListingSerializer,
    ListingToggleStatusSerializer,
    ListingWriteSerializer,
)


def apply_filters(queryset, params):
    """Applies the validated parameters (validated_data of ListingFilterSerializer) to the queryset."""
    # Keyword search: EACH word must occur in the title OR the description.
    # "berlin balkon" finds listings that have both words (not necessarily next to each other).
    # icontains escapes % and _ itself, there is no SQL injection here.
    for word in params.get('search', '').split():
        queryset = queryset.filter(Q(title__icontains=word) | Q(description__icontains=word))

    if 'price_min' in params:
        queryset = queryset.filter(price__gte=params['price_min'])
    if 'price_max' in params:
        queryset = queryset.filter(price__lte=params['price_max'])
    if params.get('city'):
        queryset = queryset.filter(city__iexact=params['city'])  # «berlin» == «Berlin»
    if params.get('district'):
        queryset = queryset.filter(district__iexact=params['district'])
    if 'rooms_min' in params:
        queryset = queryset.filter(rooms__gte=params['rooms_min'])
    if 'rooms_max' in params:
        queryset = queryset.filter(rooms__lte=params['rooms_max'])
    if params.get('housing_type'):  # a list, e.g. ['apartment', 'house']
        queryset = queryset.filter(housing_type__in=params['housing_type'])

    return queryset.order_by(*params['order_by'])


def stats_queryset():
    """Base queryset: all listings with statistics and the owner in one query.

    select_related('owner') makes a JOIN, otherwise a separate query for the owner
    would be sent for every listing in the list (the N+1 problem).
    """
    return Listing.objects.with_stats().select_related('owner')


class ListingObjectMixin:
    """Looks up a single listing by <uuid:pk> with the visibility rule.

    An inactive listing is visible only to the owner. Everyone else gets 404, not 403:
    "forbidden" would confirm that such a listing exists.
    """

    def get_queryset(self):
        return stats_queryset()

    def get_object(self):
        obj = get_object_or_404(self.get_queryset(), pk=self.kwargs['pk'])
        if not obj.is_public and obj.owner_id != self.request.user.id:
            raise Http404
        # Object permissions (IsOwnerOrReadOnly) are checked AFTER hiding: otherwise for
        # an inactive listing of someone else 403 would be returned instead of 404.
        self.check_object_permissions(self.request, obj)
        return obj


# Optional token: without a token everything is public, with a token e.g. the search history is assigned to a user.
OPTIONAL_JWT = [{}, {'jwtAuth': []}]


@extend_schema_view(
    get=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Search and list active listings',
        description=(
            'Public list of **active** listings (listings of deactivated landlords are not shown) with filtering, keyword search, sorting and pagination. '
            'No token is needed. All filters are optional and can be combined. Invalid filter values '
            'return 400. A search with a keyword or any filter on the first page is saved to the search history '
            '(a keyword search is also counted for popular searches when a token is sent).'
        ),
        parameters=LISTING_FILTER_PARAMETERS,
        auth=OPTIONAL_JWT,
        responses={200: ListingSerializer, 400: validation_error({'price_min': ['price_min must not be greater than price_max.']})},
    ),
    post=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Create a listing',
        description=(
            'Publishes a new listing. Requires the **landlord** role. The owner is always the user of the '
            'token; it cannot be set in the body. Rules: `title` at least 5 characters, `description` at '
            'least 20, `price` at least 1, `rooms` from 1 to 50.'
        ),
        request=ListingWriteSerializer,
        examples=[OpenApiExample(
            'New apartment',
            value={'title': 'Bright flat near Alexanderplatz', 'description': 'Two bright rooms with a balcony, '
                   'five minutes from the subway.', 'city': 'Berlin', 'district': 'Mitte',
                   'address': 'Karl-Liebknecht-Str. 12', 'price': '85.00', 'rooms': 2,
                   'housing_type': 'apartment', 'is_active': True},
            request_only=True,
        )],
        responses={
            201: ListingSerializer,
            400: validation_error({'title': ['Ensure this field has at least 5 characters.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
        },
    ),
)
class ListingListCreateView(ListCreateAPIView):
    """GET — public list with search and filters; POST — creation (landlord)."""

    # Explicit: reading is open to everyone, including anonymous users (otherwise the default
    # IsAuthenticated would apply and GET without a token would return 401), writing — landlord only.
    permission_classes = [IsLandlordOrReadOnly]
    serializer_class = ListingSerializer

    @cached_property
    def filter_params(self):
        # Any invalid parameter -> ValidationError -> 400.
        # cached_property: checked once per request, although read in several places.
        serializer = ListingFilterSerializer(data=self.request.query_params)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def get_queryset(self):
        return apply_filters(stats_queryset().active(), self.filter_params)

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        self._save_search_history(request)  # only if there was no error above (400/404)
        return response

    def _save_search_history(self, request):
        # HEAD only checks that the URL works (monitoring, link checkers), it is not a search by a person.
        if request.method == 'HEAD':
            return
        params = self.filter_params
        # Normalize: lower case and a single space between words, so that
        # "Berlin  Balkon" and "berlin balkon" count as one query. City and district the same way.
        def normalize(value, max_length=100):
            # lower() can lengthen a string ('İ' becomes two characters), so cut to the column size:
            # a valid request must never fail on the history write.
            return ' '.join(value.lower().split())[:max_length].rstrip() or None

        criteria = {
            'keyword': normalize(params.get('search', ''), 255) or '',
            'city': normalize(params.get('city', '')),
            'district': normalize(params.get('district', '')),
            # 0 is a real filter value, so presence is checked by key, not by truthiness.
            'price_min': params.get('price_min'),
            'price_max': params.get('price_max'),
            'rooms_min': params.get('rooms_min'),
            'rooms_max': params.get('rooms_max'),
            # The list as the filter accepts it: "apartment,house".
            'housing_type': ','.join(params.get('housing_type', [])) or None,
        }
        # ordering and page are not search criteria: only sorting or paging alone is not a search.
        if not any(value not in (None, '') for value in criteria.values()):
            return
        # Paging through the results of the same search (?page=2...) is not a new search.
        if request.query_params.get('page') not in (None, '', '1'):
            return
        SearchQuery.objects.create(
            **criteria,
            user=request.user if request.user.is_authenticated else None,
        )

    def create(self, request, *args, **kwargs):
        serializer = ListingWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # The owner comes from the token. The request body cannot influence this field.
        listing = serializer.save(owner=request.user)
        # We respond with an object with statistics (a just created one has none yet).
        data = ListingSerializer(stats_queryset().get(pk=listing.pk)).data
        return Response(data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Get a listing',
        description=(
            'Public listing card. Inactive listings, and listings of a deactivated landlord, are visible only '
            'to their owner; everyone else gets 404. '
            'If a signed-in user (not the owner) opens the card, the view is recorded and counted in '
            '`views_count` (different users are counted once).'
        ),
        parameters=[LISTING_ID],
        auth=OPTIONAL_JWT,
        responses={200: ListingSerializer, 404: ERR_NOT_FOUND},
    ),
    put=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Replace a listing',
        description='Updates all editable fields. Only the **owner** (landlord) can do this.',
        parameters=[LISTING_ID],
        request=ListingWriteSerializer,
        responses={
            200: ListingSerializer,
            400: validation_error({'price': ['Ensure this value is greater than or equal to 1.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
            404: ERR_NOT_FOUND,
        },
    ),
    patch=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Update a listing partially',
        description='Updates only the sent fields. Only the **owner** (landlord) can do this.',
        parameters=[LISTING_ID],
        request=ListingWriteSerializer,
        responses={
            200: ListingSerializer,
            400: validation_error({'rooms': ['Ensure this value is less than or equal to 50.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
            404: ERR_NOT_FOUND,
        },
    ),
    delete=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Delete a listing',
        description=(
            'Deletes a listing that has **no bookings**. A listing with any booking (even a cancelled one) '
            'cannot be deleted because bookings are history; deactivate it with the toggle-status '
            'endpoint instead. Only the **owner** (landlord) can do this.'
        ),
        parameters=[LISTING_ID],
        responses={
            204: OpenApiResponse(description='Deleted. No content.'),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
            404: ERR_NOT_FOUND,
            409: OpenApiResponse(
                response=ErrorDetailSerializer,
                description='The listing has bookings and cannot be deleted.',
                examples=[OpenApiExample(
                    'Has bookings',
                    value={'detail': 'Cannot delete a listing with bookings. Deactivate it via toggle-status instead.'},
                    response_only=True)],
            ),
        },
    ),
)
class ListingDetailView(ListingObjectMixin, RetrieveUpdateDestroyAPIView):
    """GET — card (public); PUT/PATCH/DELETE — owner only."""

    permission_classes = [IsOwnerOrReadOnly]
    serializer_class = ListingSerializer

    def retrieve(self, request, *args, **kwargs):
        listing = self.get_object()
        # We record EVERY view by an authenticated user, except views by the owner
        # of their own listing. Anonymous views are not recorded.
        user = request.user
        # HEAD is handled by this same retrieve method, but it is not a view: we record only GET.
        if request.method == 'GET' and user.is_authenticated and listing.owner_id != user.id:
            ListingView.objects.create(listing=listing, user=user)
            # The counter in the response counts different people: we re-read it so that it includes this view.
            listing = stats_queryset().get(pk=listing.pk)
        return Response(ListingSerializer(listing).data)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)  # PATCH -> partial=True, PUT -> False
        listing = self.get_object()
        serializer = ListingWriteSerializer(listing, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(ListingSerializer(stats_queryset().get(pk=listing.pk)).data)

    def destroy(self, request, *args, **kwargs):
        listing = self.get_object()
        # Only a listing without bookings can be deleted. Any booking (past, current,
        # future, even cancelled) is part of the tenant's and the landlord's history, and it
        # must not be erased together with the listing. Such a listing is taken off publication
        # via toggle-status (is_active=False): bookings and history are kept.
        # State conflict -> 409. The same protection in the DB is held by on_delete=PROTECT.
        has_bookings = Response(
            {'detail': 'Cannot delete a listing with bookings. Deactivate it via toggle-status instead.'},
            status=status.HTTP_409_CONFLICT,
        )
        try:
            with transaction.atomic():
                # Lock the listing row: the same order as in bookings.services.create_booking
                # (the listing first, then the bookings). A parallel booking creation waits for us and after
                # the deletion gets a controlled 400 "listing not found" instead of losing data.
                locked = Listing.objects.select_for_update().filter(pk=listing.pk).first()
                if locked is None:  # a parallel request has already deleted it
                    raise Http404
                if locked.bookings.exists():
                    return has_bookings
                locked.delete()
        except ProtectedError:
            # A booking managed to appear between the check and DELETE: PROTECT in the DB does not let it be erased.
            return has_bookings
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(patch=extend_schema(
    tags=[TAG_LISTINGS],
    summary='Hide or show a listing',
    description=(
        'Switches `is_active`. Without a body the current value is inverted. With `{"is_active": false}` '
        'the value is set explicitly, which makes the call safe to repeat. Hidden listings disappear from '
        'public lists and cannot be booked or confirmed, but their bookings and pending requests are kept. Only the **owner** (landlord) can do this.'
    ),
    parameters=[LISTING_ID],
    request=ListingToggleStatusSerializer,
    examples=[OpenApiExample('Hide explicitly', value={'is_active': False}, request_only=True)],
    responses={
        200: ListingSerializer,
        400: validation_error({'is_active': ['Must be a valid boolean.']}),
        401: ERR_UNAUTHORIZED,
        403: ERR_FORBIDDEN,
        404: ERR_NOT_FOUND,
    },
))
class ListingToggleStatusView(ListingObjectMixin, GenericAPIView):
    """PATCH listings/<id>/toggle-status/ — hide or show the listing again."""

    permission_classes = [IsOwnerOrReadOnly]
    serializer_class = ListingToggleStatusSerializer

    def patch(self, request, pk):
        listing = self.get_object()
        serializer = ListingToggleStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # The explicit value from the body, and if there is no body — the opposite of the current one.
        listing.is_active = serializer.validated_data.get('is_active', not listing.is_active)
        # update_fields speeds up the UPDATE, but auto_now fires only for the fields in
        # this list: without 'updated_at' the modification date would not be updated.
        # The UPDATE also takes the row lock of the listing, so a parallel confirm_booking
        # (which locks the same row) sees either the old or the new value, never a mix.
        # Pending requests are NOT touched: they wait until the listing is public again (confirm is refused
        # meanwhile), the tenant can withdraw them and the owner can reject them. Confirmed bookings stay too.
        listing.save(update_fields=['is_active', 'updated_at'])
        return Response(ListingSerializer(listing).data)


@extend_schema_view(get=extend_schema(
    tags=[TAG_LISTINGS],
    summary='List my listings',
    description=(
        'All listings of the current landlord, **including inactive ones**. Supports the same filters, '
        'search, sorting and pagination as the public list. Requires the **landlord** role.'
    ),
    parameters=LISTING_FILTER_PARAMETERS,
    responses={
        200: ListingSerializer,
        400: validation_error({'ordering': ['"foo" is not a valid choice.']}),
        401: ERR_UNAUTHORIZED,
        403: ERR_FORBIDDEN,
    },
))
class MyListingsView(ListAPIView):
    """GET listings/my/ — the landlord's own listings, including inactive ones."""

    permission_classes = [IsLandlord]
    serializer_class = ListingSerializer

    def get_queryset(self):
        serializer = ListingFilterSerializer(data=self.request.query_params)
        serializer.is_valid(raise_exception=True)
        queryset = stats_queryset().filter(owner=self.request.user)  # without .active()
        return apply_filters(queryset, serializer.validated_data)


@extend_schema_view(get=extend_schema(
    tags=[TAG_LISTINGS],
    summary='List popular listings',
    description=(
        'Public list of active listings, the most viewed first. Views are counted per different '
        'signed-in user. Paginated.'
    ),
    auth=[],
    responses={200: ListingSerializer},
))
class PopularListingsView(ListAPIView):
    """GET listings/popular/ — active listings, the most viewed first."""

    permission_classes = [AllowAny]  # public
    serializer_class = ListingSerializer

    def get_queryset(self):
        # '-id' is a fallback key for stable pagination with an equal number of views.
        return stats_queryset().active().order_by('-views_count', '-id')

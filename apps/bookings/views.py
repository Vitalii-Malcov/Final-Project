from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import GenericAPIView, ListAPIView, ListCreateAPIView, RetrieveAPIView
from rest_framework.response import Response

from apps.bookings.choices.statuses import BookingStatus
from apps.bookings import services
from apps.bookings.models import Booking
from apps.bookings.serializers import (
    BookingCreateSerializer,
    BookingSerializer,
    BookingStateFilterSerializer,
    BookingStatusFilterSerializer,
    BOOKING_STATES,
)
from apps.core.openapi import (
    BOOKING_ID,
    ERR_CONFLICT,
    ERR_FORBIDDEN,
    ERR_NOT_FOUND,
    ERR_UNAUTHORIZED,
    TAG_BOOKINGS,
    validation_error,
)
from apps.core.permissions import CanManageBookings, IsTenant, IsTenantOrCanManageBookings


def booking_queryset():
    """Booking + listing + tenant in one query (otherwise N+1 in lists)."""
    return Booking.objects.select_related('listing', 'tenant')


# ---------------------------------------------------------------- tenant

@extend_schema_view(
    get=extend_schema(
        tags=[TAG_BOOKINGS],
        summary='List my bookings',
        description=(
            'Bookings made by the current tenant, newest first. Filter with `state`. '
            'Requires the **tenant** role. Paginated.'
        ),
        parameters=[OpenApiParameter(
            'state', OpenApiTypes.STR, enum=list(BOOKING_STATES),
            description=(
                '`active` - pending or confirmed and not finished yet; `completed` - confirmed and the '
                'check-out date has passed; `cancelled` - cancelled by me; `rejected` - rejected by the landlord. '
                'Without `state` all bookings are returned.'),
        )],
        responses={
            200: BookingSerializer,
            400: validation_error({'state': ['"foo" is not a valid choice.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
        },
    ),
    post=extend_schema(
        tags=[TAG_BOOKINGS],
        summary='Request a booking',
        description=(
            'Creates a booking request with status `pending`; the landlord must confirm it. '
            'Requires the **tenant** role. The listing must be active, it must not be your own, '
            'check-out must be after check-in, and the dates must not be taken by a confirmed booking. '
            'The price per night is fixed at the moment of booking.'
        ),
        request=BookingCreateSerializer,
        examples=[OpenApiExample(
            'Book a flat',
            value={'listing': '0197a1c2-7b3e-7c11-9a4d-2f6e8b1d3c55', 'start_date': '2027-02-10',
                   'end_date': '2027-02-14'},
            request_only=True,
        )],
        responses={
            201: BookingSerializer,
            400: validation_error({'end_date': ['End date must be after the start date.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
            409: ERR_CONFLICT,
        },
    ),
)
class BookingListCreateView(ListCreateAPIView):
    """GET bookings/ — my bookings (?state=); POST bookings/ — create a booking. Tenant only."""

    permission_classes = [IsTenant]
    serializer_class = BookingSerializer

    def get_queryset(self):
        params = BookingStateFilterSerializer(data=self.request.query_params)
        params.is_valid(raise_exception=True)
        state = params.validated_data.get('state')

        # Own bookings: other people's are not visible here at all.
        queryset = booking_queryset().filter(tenant=self.request.user)
        if state == 'active':
            queryset = queryset.active()        # pending/confirmed and not finished yet
        elif state == 'completed':
            queryset = queryset.completed()     # confirmed and check-out already reached
        elif state == 'cancelled':
            queryset = queryset.filter(status=BookingStatus.CANCELLED)
        elif state == 'rejected':
            queryset = queryset.filter(status=BookingStatus.REJECTED)
        # '-id' is a fallback key for stable pagination when created_at is equal.
        return queryset.order_by('-created_at', '-id')

    def create(self, request, *args, **kwargs):
        serializer = BookingCreateSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)  # invalid data -> 400
        booking = serializer.save()                # rules and locks: services.create_booking
        return Response(BookingSerializer(booking_queryset().get(pk=booking.pk)).data,
                        status=status.HTTP_201_CREATED)


@extend_schema_view(patch=extend_schema(
    tags=[TAG_BOOKINGS],
    summary='Cancel a booking',
    description=(
        'Cancels a booking; `cancelled_by` in the answer says who did it. '
        'The **tenant** can cancel their own booking: a **pending** request at any time, even after it has '
        'expired, and a **confirmed** booking up to a configured number of days before check-in '
        '(default 1 day), later the answer is 409. '
        'The **landlord** (owner of the listing) can cancel only a **confirmed** booking and only before the '
        'check-in day; a pending request must be rejected instead (409 "Use reject for pending requests."), '
        'and after check-in the answer is 409. Anyone else gets 404. Requires the tenant or landlord role. '
        'No request body.'
    ),
    parameters=[BOOKING_ID],
    request=None,
    responses={200: BookingSerializer, 401: ERR_UNAUTHORIZED, 403: ERR_FORBIDDEN, 404: ERR_NOT_FOUND,
               409: ERR_CONFLICT},
))
class BookingCancelView(GenericAPIView):
    """PATCH bookings/<id>/cancel/ — the tenant or the listing owner cancels a booking."""

    permission_classes = [IsTenantOrCanManageBookings]
    serializer_class = BookingSerializer

    def patch(self, request, pk):
        # Only a booking of this user (as tenant) or on their listing (as owner): for someone else's id
        # the answer is 404, we do not reveal it exists. The rules per side live in services.cancel_booking.
        get_object_or_404(Booking, Q(tenant=request.user) | Q(listing__owner=request.user), pk=pk)
        services.cancel_booking(pk, request.user)
        return Response(BookingSerializer(booking_queryset().get(pk=pk)).data)


# ------------------------------------------------------ tenant and owner

@extend_schema_view(get=extend_schema(
    tags=[TAG_BOOKINGS],
    summary='Get a booking',
    description=(
        'One booking. It is visible only to its tenant and to the owner of the booked listing; '
        'everyone else gets 404.'
    ),
    parameters=[BOOKING_ID],
    responses={200: BookingSerializer, 401: ERR_UNAUTHORIZED, 404: ERR_NOT_FOUND},
))
class BookingDetailView(RetrieveAPIView):
    """GET bookings/<id>/ — a booking is visible only to the tenant and the listing owner."""

    serializer_class = BookingSerializer  # permissions: default IsAuthenticated + queryset filter

    def get_queryset(self):
        user = self.request.user
        # A booking is visible to its tenant OR the home owner. Everyone else gets 404: the filter
        # in the queryset is both the permission check and hides other people's bookings.
        return booking_queryset().filter(Q(tenant=user) | Q(listing__owner=user))


# ----------------------------------------------------------------- owner

@extend_schema_view(get=extend_schema(
    tags=[TAG_BOOKINGS],
    summary='List booking requests for my listings',
    description=(
        'Bookings made on listings owned by the current landlord, newest first. Filter with `status`. '
        'Requires the **landlord** permission to manage bookings. Paginated.'
    ),
    parameters=[OpenApiParameter(
        'status', OpenApiTypes.STR, enum=BookingStatus.values,
        description='Only bookings with this status.')],
    responses={
        200: BookingSerializer,
        400: validation_error({'status': ['"foo" is not a valid choice.']}),
        401: ERR_UNAUTHORIZED,
        403: ERR_FORBIDDEN,
    },
))
class BookingRequestsView(ListAPIView):
    """GET bookings/requests/ — requests for my listings (?status=). Landlord only."""

    permission_classes = [CanManageBookings]
    serializer_class = BookingSerializer

    def get_queryset(self):
        params = BookingStatusFilterSerializer(data=self.request.query_params)
        params.is_valid(raise_exception=True)

        queryset = booking_queryset().filter(listing__owner=self.request.user)
        if 'status' in params.validated_data:
            queryset = queryset.filter(status=params.validated_data['status'])
        return queryset.order_by('-created_at', '-id')


@extend_schema_view(patch=extend_schema(
    tags=[TAG_BOOKINGS],
    summary='Confirm a booking request',
    description=(
        'The landlord confirms a pending request for one of their listings. The dates become '
        'taken, and other pending requests with overlapping dates are rejected automatically. '
        'Fails with 409 if the request is not pending, has expired, or the dates are already taken. '
        'No request body.'
    ),
    parameters=[BOOKING_ID],
    request=None,
    responses={200: BookingSerializer, 401: ERR_UNAUTHORIZED, 403: ERR_FORBIDDEN, 404: ERR_NOT_FOUND,
               409: ERR_CONFLICT},
))
class BookingConfirmView(GenericAPIView):
    """PATCH bookings/<id>/confirm/ — the owner confirms a request.

    The most sensitive place of the project: after confirmation the dates count as taken.
    Locks and protection against double confirmation of overlapping dates: services.confirm_booking.
    """

    permission_classes = [CanManageBookings]
    serializer_class = BookingSerializer

    def patch(self, request, pk):
        # Only requests for the owner's OWN listings; others -> 404.
        get_object_or_404(Booking, pk=pk, listing__owner=request.user)
        services.confirm_booking(pk, request.user)
        return Response(BookingSerializer(booking_queryset().get(pk=pk)).data)


@extend_schema_view(patch=extend_schema(
    tags=[TAG_BOOKINGS],
    summary='Reject a booking request',
    description=(
        'The landlord rejects a pending request for one of their listings, including an expired one. '
        'Fails with 409 if the booking is not pending. No request body.'
    ),
    parameters=[BOOKING_ID],
    request=None,
    responses={200: BookingSerializer, 401: ERR_UNAUTHORIZED, 403: ERR_FORBIDDEN, 404: ERR_NOT_FOUND,
               409: ERR_CONFLICT},
))
class BookingRejectView(GenericAPIView):
    """PATCH bookings/<id>/reject/ — the owner rejects a request."""

    permission_classes = [CanManageBookings]
    serializer_class = BookingSerializer

    def patch(self, request, pk):
        get_object_or_404(Booking, pk=pk, listing__owner=request.user)
        services.reject_booking(pk, request.user)
        return Response(BookingSerializer(booking_queryset().get(pk=pk)).data)

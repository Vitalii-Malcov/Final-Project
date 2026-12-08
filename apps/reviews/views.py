from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiExample, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import ListCreateAPIView
from rest_framework.response import Response

from apps.bookings.models import Booking
from apps.core.openapi import (
    ERR_CONFLICT,
    ERR_FORBIDDEN,
    ERR_NOT_FOUND,
    ERR_UNAUTHORIZED,
    REVIEW_LISTING_ID,
    TAG_REVIEWS,
    validation_error,
)
from apps.core.permissions import IsTenantOrReadOnly
from apps.listings.models import Listing
from apps.reviews.models import Review
from apps.reviews.serializers import ReviewCreateSerializer, ReviewSerializer


@extend_schema_view(
    get=extend_schema(
        tags=[TAG_REVIEWS],
        summary='List reviews of a listing',
        description=(
            'Public list of reviews, newest first. Authors are shown by name only. '
            'Reviews of an inactive listing are visible only to its owner. Paginated.'
        ),
        parameters=[REVIEW_LISTING_ID],
        auth=[],
        responses={200: ReviewSerializer, 404: ERR_NOT_FOUND},
    ),
    post=extend_schema(
        tags=[TAG_REVIEWS],
        summary='Write a review',
        description=(
            'Adds a review with a rating from 1 to 5 and a comment (max. 2000 characters). '
            'Requires the **tenant** role and a **completed stay**: a confirmed booking of this tenant '
            'for this listing whose check-out date has passed, no more than a configured number of days ago '
            '(default 30). There is one review per stay; if the review period of all stays has ended, '
            'or all of them are already reviewed, the answer is 409.'
        ),
        parameters=[REVIEW_LISTING_ID],
        request=ReviewCreateSerializer,
        examples=[OpenApiExample('A review', value={'rating': 5, 'comment': 'Clean flat, friendly landlord.'},
                                 request_only=True)],
        responses={
            201: ReviewSerializer,
            400: validation_error({'rating': ['Ensure this value is less than or equal to 5.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
            404: ERR_NOT_FOUND,
            409: ERR_CONFLICT,
        },
    ),
)
class ListingReviewListCreateView(ListCreateAPIView):
    """GET listings/<id>/reviews/ — all reviews (public); POST — leave a review (tenant)."""

    # Explicit: reading is open to everyone, including anonymous users (otherwise the default IsAuthenticated would give 401).
    permission_classes = [IsTenantOrReadOnly]
    serializer_class = ReviewSerializer

    def get_listing(self):
        listing = get_object_or_404(Listing.objects.select_related('owner'), pk=self.kwargs['listing_id'])
        # An inactive listing is hidden from everyone except the owner, and so are its reviews:
        # otherwise a "hidden" listing could be detected by its reviews.
        # is_public учитывает и деактивированного владельца (owner.is_active=False).
        if not listing.is_public and listing.owner_id != self.request.user.id:
            raise Http404
        return listing

    def get_queryset(self):
        return (
            Review.objects.filter(booking__listing=self.get_listing())
            .select_related('booking__tenant')
            .order_by('-created_at', '-id')  # newest first; '-id' gives stable pagination
        )

    def create(self, request, *args, **kwargs):
        listing = self.get_listing()

        serializer = ReviewCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)  # invalid rating / empty text -> 400

        # A review is only possible after a real stay: a confirmed booking of this tenant
        # for THIS listing whose check-out has already come (BookingQuerySet.completed()).
        # A pending, cancelled, rejected or still future booking does not count.
        stays = Booking.objects.completed().filter(listing=listing, tenant=request.user)
        if not stays.exists():
            return Response(
                {'detail': 'You can review a listing only after a completed stay.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Only stays that ended recently: a review is possible for REVIEW_PERIOD_DAYS after check-out
        # (the boundary day is included). Old stays exist, but the time to review them is over.
        earliest_end = timezone.localdate() - timedelta(days=settings.REVIEW_PERIOD_DAYS)
        stays = stays.filter(end_date__gte=earliest_end)
        if not stays.exists():
            return Response(
                {'detail': 'The review period for your stays at this listing has ended.'},
                status=status.HTTP_409_CONFLICT,
            )

        # One review per stay: we take the latest stay that
        # has no review yet. If all stays already have reviews, it is a conflict.
        booking = stays.filter(review__isnull=True).order_by('-end_date').first()
        if booking is None:
            return Response(
                {'detail': 'You have already reviewed your stays at this listing.'},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            # atomic is needed so that on an IntegrityError the transaction rolls back cleanly and
            # the DB connection stays usable.
            with transaction.atomic():
                # We do NOT pass the author and the listing: they are determined by the booking.
                review = serializer.save(booking=booking)
        except IntegrityError:
            # A safety net against a race: two simultaneous POSTs picked the same booking,
            # but the UNIQUE on booking (OneToOne) in the DB lets only one through.
            return Response(
                {'detail': 'You have already reviewed your stays at this listing.'},
                status=status.HTTP_409_CONFLICT,
            )

        review = Review.objects.select_related('booking__tenant').get(pk=review.pk)
        return Response(ReviewSerializer(review).data, status=status.HTTP_201_CREATED)

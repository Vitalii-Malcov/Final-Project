from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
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
            'for this listing whose check-out date has passed. There is one review per stay; '
            'if all stays are already reviewed the answer is 409.'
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
    """GET listings/<id>/reviews/ — все отзывы (публично); POST — оставить отзыв (арендатор)."""

    # Явно: чтение открыто всем, включая анонимов (иначе дефолтный IsAuthenticated дал бы 401).
    permission_classes = [IsTenantOrReadOnly]
    serializer_class = ReviewSerializer

    def get_listing(self):
        listing = get_object_or_404(Listing, pk=self.kwargs['listing_id'])
        # Неактивное объявление скрыто от всех, кроме владельца, и его отзывы тоже:
        # иначе «скрытое» объявление можно было бы вычислить по отзывам.
        if not listing.is_active and listing.owner_id != self.request.user.id:
            raise Http404
        return listing

    def get_queryset(self):
        return (
            Review.objects.filter(booking__listing=self.get_listing())
            .select_related('booking__tenant')
            .order_by('-created_at', '-id')  # новые первыми; '-id' — стабильная пагинация
        )

    def create(self, request, *args, **kwargs):
        listing = self.get_listing()

        serializer = ReviewCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)  # неверная оценка / пустой текст -> 400

        # Отзыв — только после настоящего проживания: подтверждённая бронь этого арендатора
        # на ЭТО объявление, выезд по которой уже наступил (BookingQuerySet.completed()).
        # Pending, отменённая, отклонённая или ещё будущая бронь не считаются.
        stays = Booking.objects.completed().filter(listing=listing, tenant=request.user)
        if not stays.exists():
            return Response(
                {'detail': 'You can review a listing only after a completed stay.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Один отзыв на одно проживание: берём последнее проживание, по которому
        # отзыва ещё нет. Если все проживания уже с отзывами — конфликт.
        booking = stays.filter(review__isnull=True).order_by('-end_date').first()
        if booking is None:
            return Response(
                {'detail': 'You have already reviewed your stays at this listing.'},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            # atomic нужен, чтобы при IntegrityError транзакция откатилась чисто и
            # соединение с БД осталось рабочим.
            with transaction.atomic():
                # Автора и объявление НЕ передаём: они определяются бронью.
                review = serializer.save(booking=booking)
        except IntegrityError:
            # Страховка от гонки: два одновременных POST выбрали одну и ту же бронь,
            # но UNIQUE на booking (OneToOne) в БД пропустит только один.
            return Response(
                {'detail': 'You have already reviewed your stays at this listing.'},
                status=status.HTTP_409_CONFLICT,
            )

        review = Review.objects.select_related('booking__tenant').get(pk=review.pk)
        return Response(ReviewSerializer(review).data, status=status.HTTP_201_CREATED)

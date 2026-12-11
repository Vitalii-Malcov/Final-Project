from decimal import Decimal

from django.apps import apps
from django.conf import settings
from django.core.validators import (
    MaxLengthValidator,
    MaxValueValidator,
    MinLengthValidator,
    MinValueValidator,
)
from django.db import models
from django.db.models import Avg, Count, FloatField, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce, Length
from django.db.models.lookups import GreaterThanOrEqual, LessThanOrEqual

from apps.core.models import TimeStampedModel, UUIDv7Model
from apps.listings.choices.housing_types import HousingType


class ListingQuerySet(models.QuerySet):
    """Reusable query "pieces": Listing.objects.active().with_stats()."""

    def active(self):
        """Only publicly visible listings: active and with an active owner.

        The listings of a deactivated landlord are hidden by the owner__is_active condition, NOT by
        changing Listing.is_active: after the user is reactivated, the listings that
        were active are visible again, and those hidden by the owner stay hidden.
        """
        return self.filter(is_active=True, owner__is_active=True)

    def with_stats(self):
        """Adds views_count, reviews_count, avg_rating to every listing.

        Why Subquery and not annotate(Count('views'), Count('reviews')):
        if views and reviews are combined in one query (JOIN), the rows
        are multiplied: 5 views x 3 reviews = 15 rows, and both Count()
        return inflated numbers (you have to add distinct=True, which is
        slow). Subqueries count each table independently, nothing
        is multiplied, and sorting by these fields works like a normal one.

        Coalesce puts 0 into views_count and reviews_count: "zero views" and "zero
        reviews" are real numbers. But avg_rating without reviews stays NULL: there is no average
        rating, and inventing 0.0 is not allowed (see the sorting in search_serializers.py).

        We get the models via apps.get_model at call time: if Review were
        imported at module level, listings and reviews would import each other
        and we would get a circular import.
        """
        ListingView = apps.get_model('listings', 'ListingView')
        Review = apps.get_model('reviews', 'Review')

        views = (
            ListingView.objects.filter(listing=OuterRef('pk'))
            .order_by()                 # reset the model ordering, otherwise it ends up in GROUP BY
            .values('listing')          # group by listing
            # Every view is stored as history; popularity counts different people,
            # so repeated views by one person do not inflate it.
            .annotate(c=Count('user', distinct=True))
            .values('c')
        )
        # A review has no listing field of its own: the listing is taken from the booking (booking__listing).
        reviews = (
            Review.objects.filter(booking__listing=OuterRef('pk'))
            .order_by()
            .values('booking__listing')
            .annotate(c=Count('pk'))
            .values('c')
        )
        rating = (
            Review.objects.filter(booking__listing=OuterRef('pk'))
            .order_by()
            .values('booking__listing')
            .annotate(a=Avg('rating'))
            .values('a')
        )
        return self.annotate(
            views_count=Coalesce(Subquery(views, output_field=IntegerField()), 0),
            reviews_count=Coalesce(Subquery(reviews, output_field=IntegerField()), 0),
            # Without Coalesce: a listing without reviews has no average rating, and it is NULL (null in JSON),
            # not 0.0. A zero would look like a real "zero stars" rating, although the scale is 1-5.
            avg_rating=Subquery(rating, output_field=FloatField()),
        )


class Listing(UUIDv7Model, TimeStampedModel):
    """Listing offering a home for rent."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        # No landlord -> no listings of theirs. But if a listing has bookings,
        # CASCADE runs into PROTECT on Booking.listing, and the user deletion is cancelled.
        on_delete=models.CASCADE,
        related_name='listings',
    )
    title = models.CharField(max_length=200, validators=[MinLengthValidator(5)])
    description = models.TextField(validators=[MinLengthValidator(20), MaxLengthValidator(5000)])
    city = models.CharField(max_length=100, db_index=True)  # filtered by city most often
    district = models.CharField(max_length=100, blank=True)
    address = models.CharField(max_length=255)
    # Money is a DecimalField, not a FloatField: float stores 0.1 approximately
    # (0.1 + 0.2 = 0.30000000000000004), while in invoices the cents must add up exactly.
    price = models.DecimalField(
        max_digits=10, decimal_places=2,
        validators=[MinValueValidator(Decimal('1'))],
        help_text='Price per night',
    )
    rooms = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(50)])
    housing_type = models.CharField(max_length=16, choices=HousingType.choices)
    is_active = models.BooleanField(default=True)

    objects = ListingQuerySet.as_manager()

    @property
    def is_public(self):
        """Whether the listing is visible to everyone: it is active and its owner is not deactivated."""
        return self.is_active and self.owner.is_active

    class Meta:
        db_table = 'listings'
        ordering = ['-created_at']
        indexes = [
            # Composite indexes for real queries: "active, sorted/
            # filtered by price (or rooms)". is_active comes first because
            # it is always filtered by.
            models.Index(fields=['is_active', 'price']),
            models.Index(fields=['is_active', 'rooms']),
            models.Index(fields=['housing_type']),
        ]
        # Field validators (MinValueValidator etc.) work only in Python: in the serializer,
        # the admin, full_clean(). A direct INSERT into MySQL or Listing.objects.create() bypasses them.
        # That is why we duplicate the same rules in the DB itself as CHECK constraints (MySQL 8.0.16+
        # enforces them): nobody can save an incorrect row: not the API, not a script, not an SQL console.
        constraints = [
            models.CheckConstraint(condition=Q(price__gte=1), name='listing_price_gte_1'),
            models.CheckConstraint(condition=Q(rooms__gte=1, rooms__lte=50), name='listing_rooms_1_50'),
            # String length: CHAR_LENGTH(title) >= 5 (Length counts characters, not bytes).
            models.CheckConstraint(condition=GreaterThanOrEqual(Length('title'), 5), name='listing_title_min_5'),
            models.CheckConstraint(
                condition=GreaterThanOrEqual(Length('description'), 20), name='listing_description_min_20',
            ),
            # Upper limit: without it tens of kilobytes of text could be put into the description.
            models.CheckConstraint(
                condition=LessThanOrEqual(Length('description'), 5000), name='listing_description_max_5000',
            ),
            models.CheckConstraint(condition=~Q(city=''), name='listing_city_not_empty'),
            models.CheckConstraint(condition=~Q(address=''), name='listing_address_not_empty'),
            # choices are also checked only in Python: without CHECK 'castle' could be written into the column.
            models.CheckConstraint(
                condition=Q(housing_type__in=HousingType.values), name='listing_housing_type_valid',
            ),
        ]

    def __str__(self):
        return f'{self.title} ({self.city})'

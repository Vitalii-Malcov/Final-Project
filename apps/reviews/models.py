from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual

from apps.core.models import TimeStampedModel, UUIDv7Model


class Review(UUIDv7Model, TimeStampedModel):
    """A tenant's review and rating of a stay.

    The review is tied to a BOOKING, not to the pair "listing + author". The booking already has both
    the listing (booking.listing) and the person who stayed (booking.tenant). Separate fields
    listing and author would duplicate this data, and the DB would let them drift apart:
    a review "on behalf of" a person who did not stay in this booking, or about another home.
    Now the review author is always the booking's tenant, it cannot be written any other way.
    """

    # OneToOne: one booking (one stay) = at most one review, which is held
    # by a UNIQUE index in the DB. PROTECT: while a booking has a review, the booking cannot be deleted;
    # and bookings, in turn, are protected from deletion of the listing and the user,
    # so reviews will not disappear by cascade under any deletion.
    booking = models.OneToOneField('bookings.Booking', on_delete=models.PROTECT, related_name='review')
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField(validators=[MaxLengthValidator(2000)])

    class Meta:
        db_table = 'reviews'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(condition=Q(rating__gte=1, rating__lte=5), name='review_rating_1_5'),
            # The review text is required (the model has no blank=True): we keep this rule in the DB as well.
            models.CheckConstraint(condition=~Q(comment=''), name='review_comment_not_empty'),
            # Maximum length of the review text (the same as in the serializer).
            models.CheckConstraint(
                condition=LessThanOrEqual(Length('comment'), 2000), name='review_comment_max_2000',
            ),
        ]

    def __str__(self):
        return f'{self.booking_id}: {self.rating}/5'

    # The author and the listing are not stored but taken from the booking: the single source of truth.
    @property
    def author(self):
        return self.booking.tenant

    @property
    def listing(self):
        return self.booking.listing

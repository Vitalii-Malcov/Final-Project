from datetime import timedelta

from django.conf import settings
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.bookings.choices.statuses import BookingStatus, CancelledBy
from apps.core.models import TimeStampedModel, UUIDv7Model

# Maximum booking length in nights.
MAX_NIGHTS = 365

# clean() error code: the dates are taken by a confirmed booking. The service uses it to tell
# a state conflict (409) from invalid data (400).
DATES_TAKEN_CODE = 'dates_taken'

# Allowed status transitions: the only place that describes the booking lifecycle.
# There is no way out of a rejected or cancelled booking. A confirmed one can only be cancelled.
ALLOWED_TRANSITIONS = {
    BookingStatus.PENDING:   {BookingStatus.CONFIRMED, BookingStatus.REJECTED, BookingStatus.CANCELLED},
    BookingStatus.CONFIRMED: {BookingStatus.CANCELLED},
    BookingStatus.REJECTED:  set(),
    BookingStatus.CANCELLED: set(),
}


class BookingQuerySet(models.QuerySet):
    def overlapping(self, start_date, end_date):
        """Bookings that overlap the period [start_date, end_date).

        Two periods overlap when each one starts before the other ends:
            existing.start < new.end  AND  existing.end > new.start
        The comparisons are strict: check-out on the 10th and check-in on the 10th is no conflict,
        because the guests do not stay overnight at the same time.
        """
        return self.filter(start_date__lt=end_date, end_date__gt=start_date)

    def active(self):
        """Current and future: pending or confirmed, and not finished yet.

        Expired requests (pending, check-in already reached) do not count as active:
        they cannot be confirmed, and the DB status stays unchanged (see Booking.is_expired).
        """
        today = timezone.localdate()  # localdate: "today" in Berlin time, not UTC
        return self.filter(
            status__in=[BookingStatus.PENDING, BookingStatus.CONFIRMED],
            end_date__gt=today,
        ).exclude(status=BookingStatus.PENDING, start_date__lt=today)

    def completed(self):
        """Past: confirmed, check-out reached. Only these can be reviewed."""
        return self.filter(status=BookingStatus.CONFIRMED, end_date__lte=timezone.localdate())


class Booking(UUIDv7Model, TimeStampedModel):
    """Booking of a home for the period [start_date, end_date): end_date is the check-out day."""

    # PROTECT, not CASCADE: a booking is the history of a deal. Deleting a listing or
    # a user must not erase past and future bookings: the tenant would lose
    # the history of their trips, and the landlord would lose who stayed with them and when.
    # While a listing/user has bookings it cannot be deleted (ProtectedError);
    # instead the listing is hidden (is_active=False) and the user is deactivated.
    listing = models.ForeignKey('listings.Listing', on_delete=models.PROTECT, related_name='bookings')
    tenant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='bookings')
    start_date = models.DateField()
    end_date = models.DateField()
    # We store only the price per night, FIXED at the moment of booking (a copy of listing.price):
    # if the landlord raises the price later, the agreed booking price does not change.
    # The total is NOT stored: it is price_per_night x nights, and nights is computed from the dates.
    # Storing a computed value is redundancy: when dates or price are edited it could
    # drift from the source data. So total_price is a property (see below).
    price_per_night = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=16, choices=BookingStatus.choices, default=BookingStatus.PENDING)
    # Who cancelled the booking: set together with status=cancelled and NULL in every other status
    # (see the booking_cancelled_by_consistent constraint). A rejection is not a cancellation.
    cancelled_by = models.CharField(max_length=8, choices=CancelledBy.choices, null=True, blank=True)

    objects = BookingQuerySet.as_manager()

    class Meta:
        db_table = 'bookings'
        ordering = ['-created_at']
        constraints = [
            # Protection at DB level: even if the serializer forgets the check,
            # a booking with check-out before check-in cannot get into the table.
            models.CheckConstraint(
                condition=Q(end_date__gt=F('start_date')),
                name='booking_end_after_start',
            ),
            # Same rule as Listing.price: price per night is at least 1.
            models.CheckConstraint(condition=Q(price_per_night__gte=1), name='booking_price_per_night_gte_1'),
            # Status only from BookingStatus: Python-level choices do not stop a direct INSERT.
            models.CheckConstraint(condition=Q(status__in=BookingStatus.values), name='booking_status_valid'),
            # cancelled_by only from CancelledBy (NULL is allowed here, the next rule handles it).
            models.CheckConstraint(
                condition=Q(cancelled_by__isnull=True) | Q(cancelled_by__in=CancelledBy.values),
                name='booking_cancelled_by_valid',
            ),
            # A cancelled booking always says who cancelled it; any other booking never does.
            models.CheckConstraint(
                condition=(Q(status=BookingStatus.CANCELLED, cancelled_by__isnull=False)
                           | (~Q(status=BookingStatus.CANCELLED) & Q(cancelled_by__isnull=True))),
                name='booking_cancelled_by_consistent',
            ),
        ]
        indexes = [
            models.Index(fields=['listing', 'status']),  # overlap lookup by listing
            models.Index(fields=['tenant', 'status']),   # "my bookings"
        ]

    def __str__(self):
        return f'{self.listing_id}: {self.start_date} - {self.end_date} ({self.status})'

    @property
    def nights(self):
        return (self.end_date - self.start_date).days

    @property
    def total_price(self):
        """Booking total: computed from the price per night and the dates, not stored in the DB."""
        return self.price_per_night * self.nights

    @property
    def cancellation_deadline(self):
        """Last date when cancelling is still possible: check-in minus N days (from .env)."""
        return self.start_date - timedelta(days=settings.BOOKING_CANCELLATION_DEADLINE_DAYS)

    @property
    def is_completed(self):
        return self.status == BookingStatus.CONFIRMED and self.end_date <= timezone.localdate()

    @property
    def is_expired(self):
        """The request is expired: it awaits a reply, and the check-in day has already come.

        The DB status is not changed (the project has no background tasks): the rule is applied
        on read (active()) and on actions (such a request cannot be confirmed).
        """
        return self.status == BookingStatus.PENDING and self.start_date < timezone.localdate()

    def can_transition_to(self, new_status):
        """Whether the transition from the current status to new_status is allowed (see ALLOWED_TRANSITIONS)."""
        return new_status in ALLOWED_TRANSITIONS.get(self.status, set())

    def clean(self, check_overlap=True):
        """Rules of a single booking. They are checked by the service (full_clean) and the serializer.

        check_overlap=False turns off the overlap check: the serializer does not need it,
        because it works only under the listing lock (see services.py).
        """
        errors = {}

        if self.start_date and self.end_date:
            if self.end_date <= self.start_date:
                # Matches the CheckConstraint in the DB, but the client gets a clear 400
                # instead of an IntegrityError.
                errors['end_date'] = 'End date must be after start date.'
            elif self.nights > MAX_NIGHTS:
                errors['end_date'] = f'Booking cannot be longer than {MAX_NIGHTS} nights.'

        # "Not in the past" and "listing is active" are conditions of CREATION: for an existing booking
        # the check-in moves into the past over time, and the listing may be hidden.
        if self._state.adding and self.start_date:
            today = timezone.localdate()
            max_advance = settings.BOOKING_MAX_ADVANCE_DAYS
            if self.start_date < today:
                errors['start_date'] = 'Start date cannot be in the past.'
            elif self.start_date > today + timedelta(days=max_advance):
                errors['start_date'] = f'Check-in date cannot be more than {max_advance} days ahead.'

        if self.listing_id:
            if self.listing.owner_id == self.tenant_id:
                errors['listing'] = 'You cannot book your own listing.'
            elif self._state.adding and not self.listing.is_public:  # hidden or the owner is deactivated
                errors['listing'] = 'Listing not found or not available for booking.'

        if check_overlap and not errors and self.listing_id and self.start_date and self.end_date:
            # Overlap with a CONFIRMED booking of this listing. exclude(pk=...) is needed
            # so that a booking does not conflict with itself when it is confirmed.
            taken = (
                Booking.objects.filter(listing_id=self.listing_id, status=BookingStatus.CONFIRMED)
                .overlapping(self.start_date, self.end_date)
                .exclude(pk=self.pk)
                .exists()
            )
            if taken:
                errors[NON_FIELD_ERRORS] = ValidationError(
                    'The listing is already booked for these dates.', code=DATES_TAKEN_CODE,
                )

        if errors:
            raise ValidationError(errors)

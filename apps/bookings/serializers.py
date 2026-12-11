from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.bookings.choices.statuses import BookingStatus
from apps.bookings import services
from apps.bookings.models import Booking
from apps.listings.models import Listing
from apps.listings.serializers import OwnerSerializer

# Values of ?state= for GET bookings/ -> see BookingListView.get_queryset.
BOOKING_STATES = ('active', 'completed', 'cancelled', 'rejected')


class BookingListingSerializer(serializers.ModelSerializer):
    """Short listing data inside a booking (so the full nested object is not sent)."""

    class Meta:
        model = Listing
        fields = ('id', 'title', 'city', 'district', 'address')
        read_only_fields = fields
        extra_kwargs = {
            'id': {'help_text': 'Listing ID (UUID).'},
            'title': {'help_text': 'Listing title.'},
            'city': {'help_text': 'City.'},
            'district': {'help_text': 'District.'},
            'address': {'help_text': 'Street address.'},
        }


class BookingSerializer(serializers.ModelSerializer):
    """Reading a booking. nights, cancellation_deadline, is_completed are model properties."""

    listing = BookingListingSerializer(read_only=True, help_text='The booked listing (short data).')
    # The landlord needs to know who is booking: we return id and name, without email and phone.
    tenant = OwnerSerializer(read_only=True, help_text='The tenant who booked (name only).')
    nights = serializers.IntegerField(read_only=True, help_text='Number of nights.')
    cancellation_deadline = serializers.DateField(
        read_only=True, help_text='Last day on which the tenant can still cancel.',
    )
    is_completed = serializers.BooleanField(
        read_only=True, help_text='True when the booking is confirmed and the check-out date has passed.',
    )
    # A model property (price_per_night x nights), not a table column.
    # max_digits=14, not 12: a price per night of up to 99 999 999.99 and up to 365 nights give a total of up to
    # 36 499 999 996.35 (13 digits with decimals). With 12 digits DRF would fail with a 500 on expensive bookings.
    total_price = serializers.DecimalField(
        max_digits=14, decimal_places=2, read_only=True, help_text='Price per night multiplied by the number of nights.',
    )

    class Meta:
        model = Booking
        fields = (
            'id', 'listing', 'tenant', 'start_date', 'end_date', 'nights',
            'price_per_night', 'total_price', 'status', 'cancelled_by', 'cancellation_deadline', 'is_completed',
            'created_at', 'updated_at',
        )
        read_only_fields = fields
        extra_kwargs = {
            'id': {'help_text': 'Booking ID (UUID).'},
            'start_date': {'help_text': 'Check-in date.'},
            'end_date': {'help_text': 'Check-out date.'},
            'price_per_night': {'help_text': 'Price per night, fixed when the booking was made.'},
            'status': {'help_text': 'Booking status: pending, confirmed, rejected or cancelled.'},
            'cancelled_by': {'help_text': 'Who cancelled the booking: tenant or landlord. Null unless cancelled.'},
            'created_at': {'help_text': 'Creation time.'},
            'updated_at': {'help_text': 'Last change time.'},
        }


class BookingCreateSerializer(serializers.ModelSerializer):
    """Creating a booking: checks what can be checked without locks.

    The rules of a single booking (dates, own listing, listing activity) are described in
    Booking.clean() and are not duplicated here. There is intentionally NO "dates are free"
    check here: it depends on other bookings and runs under the listing lock
    (services.create_booking), otherwise a parallel request could slip through
    between the check and the write.
    """

    # A non-existent id and an inactive listing give the same 400 response (the error text
    # about an inactive listing comes from Booking.clean()): we do not reveal that a hidden one exists.
    listing = serializers.PrimaryKeyRelatedField(
        queryset=Listing.objects.all(),
        error_messages={
            'does_not_exist': 'Listing not found or not available for booking.',
            'incorrect_type': 'Listing id must be a valid UUID.',
        },
        help_text='ID (UUID) of the listing to book.',
    )

    class Meta:
        model = Booking
        fields = ('listing', 'start_date', 'end_date')
        extra_kwargs = {
            'start_date': {'help_text': 'Check-in date (YYYY-MM-DD).'},
            'end_date': {'help_text': 'Check-out date (YYYY-MM-DD). Must be after the check-in date.'},
        }

    def validate(self, attrs):
        booking = Booking(tenant=self.context['request'].user, **attrs)
        try:
            booking.clean(check_overlap=False)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return attrs

    def create(self, validated_data):
        return services.create_booking(self.context['request'].user, validated_data)


class BookingStateFilterSerializer(serializers.Serializer):
    """Validation of ?state= for GET bookings/."""

    state = serializers.ChoiceField(required=False, choices=BOOKING_STATES, help_text='Booking state filter.')


class BookingStatusFilterSerializer(serializers.Serializer):
    """Validation of ?status= for GET bookings/requests/."""

    status = serializers.ChoiceField(required=False, choices=BookingStatus.choices)

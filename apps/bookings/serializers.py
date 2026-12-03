from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.bookings.choices.statuses import BookingStatus
from apps.bookings import services
from apps.bookings.models import Booking
from apps.listings.models import Listing
from apps.listings.serializers import OwnerSerializer

# Значения ?state= для GET bookings/ -> см. BookingListView.get_queryset.
BOOKING_STATES = ('active', 'completed', 'cancelled', 'rejected')


class BookingListingSerializer(serializers.ModelSerializer):
    """Краткие данные объявления внутри брони (чтобы не гонять вложенный полный объект)."""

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
    """Чтение брони. nights, cancellation_deadline, is_completed — свойства модели."""

    listing = BookingListingSerializer(read_only=True, help_text='The booked listing (short data).')
    # Арендодателю нужно знать, кто бронирует: отдаём id и имя, без email и телефона.
    tenant = OwnerSerializer(read_only=True, help_text='The tenant who booked (name only).')
    nights = serializers.IntegerField(read_only=True, help_text='Number of nights.')
    cancellation_deadline = serializers.DateField(
        read_only=True, help_text='Last day on which the tenant can still cancel.',
    )
    is_completed = serializers.BooleanField(
        read_only=True, help_text='True when the booking is confirmed and the check-out date has passed.',
    )
    # Свойство модели (price_per_night x nights), а не колонка таблицы.
    total_price = serializers.DecimalField(
        max_digits=12, decimal_places=2, read_only=True, help_text='Price per night multiplied by the number of nights.',
    )

    class Meta:
        model = Booking
        fields = (
            'id', 'listing', 'tenant', 'start_date', 'end_date', 'nights',
            'price_per_night', 'total_price', 'status', 'cancellation_deadline', 'is_completed',
            'created_at', 'updated_at',
        )
        read_only_fields = fields
        extra_kwargs = {
            'id': {'help_text': 'Booking ID (UUID).'},
            'start_date': {'help_text': 'Check-in date.'},
            'end_date': {'help_text': 'Check-out date.'},
            'price_per_night': {'help_text': 'Price per night, fixed when the booking was made.'},
            'status': {'help_text': 'Booking status: pending, confirmed, rejected or cancelled.'},
            'created_at': {'help_text': 'Creation time.'},
            'updated_at': {'help_text': 'Last change time.'},
        }


class BookingCreateSerializer(serializers.ModelSerializer):
    """Создание брони: проверяет то, что можно проверить без блокировок.

    Правила одной брони (даты, своё объявление, активность объявления) описаны в
    Booking.clean() и здесь не дублируются. Проверки «даты свободны» здесь НЕТ
    намеренно: она зависит от других броней и выполняется под блокировкой
    объявления (services.create_booking), иначе между проверкой и записью успеет
    проскочить параллельный запрос.
    """

    # Несуществующий id и неактивное объявление дают одинаковый ответ 400 (текст ошибки
    # про неактивное объявление задаёт Booking.clean()): наличие скрытого не раскрываем.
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
    """Проверка ?state= у GET bookings/."""

    state = serializers.ChoiceField(required=False, choices=BOOKING_STATES, help_text='Booking state filter.')


class BookingStatusFilterSerializer(serializers.Serializer):
    """Проверка ?status= у GET bookings/requests/."""

    status = serializers.ChoiceField(required=False, choices=BookingStatus.choices)

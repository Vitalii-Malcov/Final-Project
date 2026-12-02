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


class BookingSerializer(serializers.ModelSerializer):
    """Чтение брони. nights, cancellation_deadline, is_completed — свойства модели."""

    listing = BookingListingSerializer(read_only=True)
    # Арендодателю нужно знать, кто бронирует: отдаём id и имя, без email и телефона.
    tenant = OwnerSerializer(read_only=True)
    nights = serializers.IntegerField(read_only=True)
    cancellation_deadline = serializers.DateField(read_only=True)
    is_completed = serializers.BooleanField(read_only=True)
    # Свойство модели (price_per_night x nights), а не колонка таблицы.
    total_price = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = Booking
        fields = (
            'id', 'listing', 'tenant', 'start_date', 'end_date', 'nights',
            'price_per_night', 'total_price', 'status', 'cancellation_deadline', 'is_completed',
            'created_at', 'updated_at',
        )
        read_only_fields = fields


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
    )

    class Meta:
        model = Booking
        fields = ('listing', 'start_date', 'end_date')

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

    state = serializers.ChoiceField(required=False, choices=BOOKING_STATES)


class BookingStatusFilterSerializer(serializers.Serializer):
    """Проверка ?status= у GET bookings/requests/."""

    status = serializers.ChoiceField(required=False, choices=BookingStatus.choices)

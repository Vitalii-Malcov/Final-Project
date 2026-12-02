from django.db.models import Q
from django.shortcuts import get_object_or_404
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
)
from apps.core.permissions import CanManageBookings, IsTenant


def booking_queryset():
    """Бронь + объявление + арендатор одним запросом (иначе N+1 в списках)."""
    return Booking.objects.select_related('listing', 'tenant')


# ---------------------------------------------------------------- арендатор

class BookingListCreateView(ListCreateAPIView):
    """GET bookings/ — мои брони (?state=); POST bookings/ — создать бронь. Только арендатор."""

    permission_classes = [IsTenant]
    serializer_class = BookingSerializer

    def get_queryset(self):
        params = BookingStateFilterSerializer(data=self.request.query_params)
        params.is_valid(raise_exception=True)
        state = params.validated_data.get('state')

        # Свои брони: чужие здесь не видны вообще.
        queryset = booking_queryset().filter(tenant=self.request.user)
        if state == 'active':
            queryset = queryset.active()        # pending/confirmed и ещё не закончились
        elif state == 'completed':
            queryset = queryset.completed()     # confirmed и выезд уже наступил
        elif state == 'cancelled':
            queryset = queryset.filter(status=BookingStatus.CANCELLED)
        elif state == 'rejected':
            queryset = queryset.filter(status=BookingStatus.REJECTED)
        # '-id' — запасной ключ для стабильной пагинации при равном created_at.
        return queryset.order_by('-created_at', '-id')

    def create(self, request, *args, **kwargs):
        serializer = BookingCreateSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)  # неверные данные -> 400
        booking = serializer.save()                # правила и блокировки: services.create_booking
        return Response(BookingSerializer(booking_queryset().get(pk=booking.pk)).data,
                        status=status.HTTP_201_CREATED)


class BookingCancelView(GenericAPIView):
    """PATCH bookings/<id>/cancel/ — арендатор отменяет свою бронь."""

    permission_classes = [IsTenant]
    serializer_class = BookingSerializer

    def patch(self, request, pk):
        # Только СВОЯ бронь: по чужой id ответ 404, существование не раскрываем.
        get_object_or_404(Booking, pk=pk, tenant=request.user)
        services.cancel_booking(pk, request.user)
        return Response(BookingSerializer(booking_queryset().get(pk=pk)).data)


# ------------------------------------------------------ арендатор и владелец

class BookingDetailView(RetrieveAPIView):
    """GET bookings/<id>/ — бронь видят только арендатор и владелец объявления."""

    serializer_class = BookingSerializer  # права: дефолтный IsAuthenticated + фильтр queryset

    def get_queryset(self):
        user = self.request.user
        # Бронь видит её арендатор ИЛИ владелец жилья. Остальные получают 404: фильтр
        # в queryset одновременно и проверка прав, и скрывает чужие брони.
        return booking_queryset().filter(Q(tenant=user) | Q(listing__owner=user))


# ----------------------------------------------------------------- владелец

class BookingRequestsView(ListAPIView):
    """GET bookings/requests/ — заявки на мои объявления (?status=). Только арендодатель."""

    permission_classes = [CanManageBookings]
    serializer_class = BookingSerializer

    def get_queryset(self):
        params = BookingStatusFilterSerializer(data=self.request.query_params)
        params.is_valid(raise_exception=True)

        queryset = booking_queryset().filter(listing__owner=self.request.user)
        if 'status' in params.validated_data:
            queryset = queryset.filter(status=params.validated_data['status'])
        return queryset.order_by('-created_at', '-id')


class BookingConfirmView(GenericAPIView):
    """PATCH bookings/<id>/confirm/ — владелец подтверждает заявку.

    Самое чувствительное место проекта: после подтверждения даты считаются занятыми.
    Блокировки и защита от двойного подтверждения пересекающихся дат: services.confirm_booking.
    """

    permission_classes = [CanManageBookings]
    serializer_class = BookingSerializer

    def patch(self, request, pk):
        # Только заявки на СВОИ объявления; чужие -> 404.
        get_object_or_404(Booking, pk=pk, listing__owner=request.user)
        services.confirm_booking(pk, request.user)
        return Response(BookingSerializer(booking_queryset().get(pk=pk)).data)


class BookingRejectView(GenericAPIView):
    """PATCH bookings/<id>/reject/ — владелец отклоняет заявку."""

    permission_classes = [CanManageBookings]
    serializer_class = BookingSerializer

    def patch(self, request, pk):
        get_object_or_404(Booking, pk=pk, listing__owner=request.user)
        services.reject_booking(pk, request.user)
        return Response(BookingSerializer(booking_queryset().get(pk=pk)).data)

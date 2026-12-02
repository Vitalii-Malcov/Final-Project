"""Сервисный слой броней: действия над бронью и их блокировки.

Правила одной брони (даты, пересечения) описаны в Booking.clean(), переходы статусов
в ALLOWED_TRANSITIONS. Здесь они собираются в действия: каждая функция работает в
одной транзакции и берёт блокировки, чтобы параллельные запросы не обошли проверки.
Views только разбирают запрос и проверяют права, всю логику вызывают отсюда.
"""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import APIException

from apps.bookings.choices.statuses import BookingStatus
from apps.bookings.models import DATES_TAKEN_CODE, Booking
from apps.listings.models import Listing


class BookingConflict(APIException):
    """409 Conflict: запрос корректен, но противоречит ТЕКУЩЕМУ состоянию данных.

    Отличие от 400: при 400 клиент прислал неверные данные (даты в прошлом). При 409
    данные верные, но сейчас действие невозможно (даты заняты, бронь уже
    подтверждена, срок отмены прошёл). Позже, в другом состоянии, тот же запрос
    мог бы пройти.

    Исключение, брошенное внутри `with transaction.atomic()`, ОТКАТЫВАЕТ транзакцию
    целиком, так что частично применённых изменений не останется.
    """

    status_code = status.HTTP_409_CONFLICT
    default_detail = 'Conflict with the current state of the booking.'
    default_code = 'conflict'


def lock_listing(listing_id):
    """Берёт блокировку на строку объявления до конца текущей транзакции.

    SELECT ... FOR UPDATE: пока транзакция не завершилась, любая другая транзакция,
    которая тоже пытается заблокировать эту же строку, ЖДЁТ. Это превращает
    «проверить пересечения -> записать» из двух шагов, между которыми может вклиниться
    параллельный запрос, в один неделимый шаг.

    Блокируем именно объявление, а не брони: пересечения ищутся среди всех броней
    объявления, включая ещё не существующие. Заблокировать то, чего нет, нельзя,
    а строка объявления есть всегда и служит «замком» для всех его броней.
    Работает ТОЛЬКО внутри transaction.atomic(): вне транзакции блокировка
    снимается сразу после запроса, и смысла в ней нет.
    """
    return Listing.objects.select_for_update().get(pk=listing_id)


def _has_dates_taken(exc):
    """Есть ли среди ошибок clean() «даты заняты» (это 409, а не 400)."""
    return any(
        error.code == DATES_TAKEN_CODE
        for errors in exc.error_dict.values() for error in errors
    )


def _check_transition(booking, new_status, message):
    if not booking.can_transition_to(new_status):
        raise BookingConflict(message)


def create_booking(tenant, validated_data):
    """Создаёт заявку на бронь (pending) от имени арендатора."""
    with transaction.atomic():
        # Замок на объявление: создание и подтверждение броней этого объявления
        # выстраиваются в очередь, а не выполняются одновременно. Объявление
        # перечитываем уже под замком: цена и активность могли измениться.
        listing = lock_listing(validated_data['listing'].pk)

        booking = Booking(
            listing=listing,
            tenant=tenant,
            start_date=validated_data['start_date'],
            end_date=validated_data['end_date'],
            # Цена за ночь ФИКСИРУЕТСЯ сейчас (копия listing.price). Если арендодатель потом
            # поднимет цену объявления, договорённая цена брони не изменится.
            # total_price отдельно не сохраняем: его вычисляет свойство модели.
            price_per_night=listing.price,
        )
        try:
            booking.full_clean()
        except DjangoValidationError as exc:
            # Даты заняты подтверждённой бронью: данные верные, но состояние не позволяет -> 409.
            if hasattr(exc, 'error_dict') and _has_dates_taken(exc) and len(exc.error_dict) == 1:
                raise BookingConflict('The listing is already booked for these dates.')
            # Остальное — неверные данные (например, объявление скрыли за миг до записи) -> 400.
            raise serializers.ValidationError(exc.message_dict)

        # Пересечение с СОБСТВЕННОЙ заявкой того же арендатора: две заявки на одни
        # и те же даты от одного человека — это ошибка или двойной клик.
        # (pending чужих не мешает: это лишь заявки, выберет арендодатель.)
        if Booking.objects.filter(listing=listing, tenant=tenant, status=BookingStatus.PENDING) \
                .overlapping(booking.start_date, booking.end_date).exists():
            raise BookingConflict('You already have a pending request for overlapping dates.')

        booking.save()
    return booking


def confirm_booking(booking_id, landlord):
    """Владелец подтверждает заявку; пересекающиеся pending отклоняются автоматически."""
    with transaction.atomic():
        # ШАГ 1. Замок на объявление. Два параллельных confirm по одному объявлению
        # идут строго друг за другом. Без замка оба прочли бы «подтверждённых
        # пересечений нет», оба записали бы confirmed, и даты оказались бы заняты
        # двумя бронями сразу. Порядок блокировок всегда «объявление -> бронь»,
        # так транзакции не могут заблокировать друг друга навечно (deadlock).
        listing_id = Booking.objects.values_list('listing_id', flat=True).get(
            pk=booking_id, listing__owner=landlord,
        )
        lock_listing(listing_id)

        # ШАГ 2. Перечитываем бронь УЖЕ под замком: пока мы ждали, соседний confirm
        # мог отклонить именно эту заявку, и статус из первого чтения устарел.
        booking = Booking.objects.select_for_update().get(pk=booking_id)

        _check_transition(
            booking, BookingStatus.CONFIRMED,
            f'Only pending bookings can be confirmed (current status: "{booking.status}").',
        )
        if booking.is_expired:
            raise BookingConflict('Booking request has expired.')

        # ШАГ 3. Подтверждаем, но сначала проверяем правила брони уже в новом статусе:
        # конфликт с другой подтверждённой бронью -> 409.
        booking.status = BookingStatus.CONFIRMED
        try:
            booking.full_clean()
        except DjangoValidationError as exc:
            if hasattr(exc, 'error_dict') and _has_dates_taken(exc):
                raise BookingConflict('These dates are already taken by another confirmed booking.')
            raise BookingConflict(' '.join(exc.messages))
        booking.save(update_fields=['status', 'updated_at'])  # без updated_at дата изменения не обновится

        # ШАГ 4. Все остальные pending с пересекающимися датами отклоняем автоматически:
        # они больше не могут быть подтверждены, и арендаторам незачем ждать вечно.
        # update() — один UPDATE для всех строк сразу. Он НЕ вызывает save(), поэтому
        # auto_now не срабатывает, и updated_at выставляем вручную.
        Booking.objects.filter(listing_id=booking.listing_id, status=BookingStatus.PENDING) \
            .overlapping(booking.start_date, booking.end_date) \
            .exclude(pk=booking.pk) \
            .update(status=BookingStatus.REJECTED, updated_at=timezone.now())
    return booking


def reject_booking(booking_id, landlord):
    """Владелец отклоняет заявку."""
    with transaction.atomic():
        # Блокируем бронь и перечитываем: параллельный confirm мог её уже изменить.
        # Замок на объявление не нужен: отклонение освобождает даты и ничего не занимает.
        booking = Booking.objects.select_for_update().get(pk=booking_id, listing__owner=landlord)

        _check_transition(
            booking, BookingStatus.REJECTED,
            f'Only pending bookings can be rejected (current status: "{booking.status}").',
        )
        booking.status = BookingStatus.REJECTED
        booking.save(update_fields=['status', 'updated_at'])
    return booking


def cancel_booking(booking_id, tenant):
    """Арендатор отменяет свою бронь."""
    with transaction.atomic():
        # Блокируем строку брони и перечитываем её: пока мы проверяли, владелец мог
        # успеть подтвердить/отклонить бронь, и статус из первого чтения устарел.
        booking = Booking.objects.select_for_update().get(pk=booking_id, tenant=tenant)

        _check_transition(
            booking, BookingStatus.CANCELLED,
            f'A booking with status "{booking.status}" cannot be cancelled.',
        )
        # Отменять можно не позже, чем за N дней до заезда (N из .env, по умолчанию 1).
        # Свойство cancellation_deadline = start_date - N дней. Сравниваем с «сегодня»
        # по Берлину: в сам день дедлайна отмена ещё разрешена, на следующий уже нет.
        if timezone.localdate() > booking.cancellation_deadline:
            raise BookingConflict(
                f'Cancellation deadline has passed (last day to cancel: {booking.cancellation_deadline}).'
            )
        booking.status = BookingStatus.CANCELLED
        booking.save(update_fields=['status', 'updated_at'])
    return booking

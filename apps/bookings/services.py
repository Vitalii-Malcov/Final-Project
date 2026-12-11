"""Booking service layer: actions on a booking and their locks.

The rules of a single booking (dates, overlaps) are described in Booking.clean(), the status transitions
in ALLOWED_TRANSITIONS. Here they are assembled into actions: each function runs in
one transaction and takes locks, so that parallel requests cannot bypass the checks.
Views only parse the request and check permissions, and call all the logic from here.
"""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import APIException, PermissionDenied

from apps.bookings.choices.statuses import BookingStatus, CancelledBy
from apps.bookings.models import DATES_TAKEN_CODE, Booking
from apps.listings.models import Listing


class BookingConflict(APIException):
    """409 Conflict: the request is valid but contradicts the CURRENT state of the data.

    Difference from 400: with 400 the client sent invalid data (dates in the past). With 409
    the data is valid, but the action is impossible right now (dates are taken, the booking is already
    confirmed, the cancellation deadline has passed). Later, in another state, the same request
    could succeed.

    An exception raised inside `with transaction.atomic()` ROLLS BACK the whole
    transaction, so no partially applied changes remain.
    """

    status_code = status.HTTP_409_CONFLICT
    default_detail = 'Conflict with the current state of the booking.'
    default_code = 'conflict'


def lock_listing(listing_id):
    """Takes a lock on the listing row until the end of the current transaction.

    SELECT ... FOR UPDATE: until the transaction finishes, any other transaction
    that also tries to lock this same row WAITS. This turns
    "check overlaps -> write" from two steps, between which a parallel request can wedge in,
    into one indivisible step.

    We lock the listing, not the bookings: overlaps are searched among all bookings
    of the listing, including those that do not exist yet. You cannot lock what does not exist,
    but the listing row always exists and serves as a "lock" for all its bookings.
    Works ONLY inside transaction.atomic(): outside a transaction the lock
    is released right after the query, and it is pointless.
    """
    return Listing.objects.select_for_update().get(pk=listing_id)


def _has_dates_taken(exc):
    """Whether the clean() errors include "dates are taken" (that is 409, not 400)."""
    return any(
        error.code == DATES_TAKEN_CODE
        for errors in exc.error_dict.values() for error in errors
    )


def _check_transition(booking, new_status, message):
    if not booking.can_transition_to(new_status):
        raise BookingConflict(message)


def create_booking(tenant, validated_data):
    """Creates a booking request (pending) on behalf of the tenant."""
    with transaction.atomic():
        # Lock on the listing: creating and confirming bookings of this listing
        # are queued up instead of running at the same time. The listing is
        # re-read under the lock: price and activity may have changed.
        try:
            listing = lock_listing(validated_data['listing'].pk)
        except Listing.DoesNotExist:
            # The listing was deleted between the serializer check and the lock: the same 400
            # as for a non-existent id (the format of PrimaryKeyRelatedField).
            raise serializers.ValidationError({'listing': ['Listing not found or not available for booking.']})

        booking = Booking(
            listing=listing,
            tenant=tenant,
            start_date=validated_data['start_date'],
            end_date=validated_data['end_date'],
            # The price per night is FIXED now (a copy of listing.price). If the landlord later
            # raises the listing price, the agreed booking price does not change.
            # total_price is not stored separately: it is computed by a model property.
            price_per_night=listing.price,
        )
        try:
            booking.full_clean()
        except DjangoValidationError as exc:
            # Dates are taken by a confirmed booking: the data is valid, but the state does not allow it -> 409.
            if hasattr(exc, 'error_dict') and _has_dates_taken(exc) and len(exc.error_dict) == 1:
                raise BookingConflict('The listing is already booked for these dates.')
            # Anything else is invalid data (e.g. the listing was hidden a moment before the write) -> 400.
            raise serializers.ValidationError(exc.message_dict)

        # Overlap with the same tenant's OWN request: two requests for the same
        # dates from one person are a mistake or a double click.
        # (Other people's pending requests do not interfere: they are only requests, the landlord will choose.)
        if Booking.objects.filter(listing=listing, tenant=tenant, status=BookingStatus.PENDING) \
                .overlapping(booking.start_date, booking.end_date).exists():
            raise BookingConflict('You already have a pending request for overlapping dates.')

        booking.save()
    return booking


def confirm_booking(booking_id, landlord):
    """The owner confirms a request; overlapping pending requests are rejected automatically."""
    with transaction.atomic():
        # STEP 1. Lock on the listing. Two parallel confirms for one listing
        # run strictly one after the other. Without the lock both would read "there are no
        # confirmed overlaps", both would write confirmed, and the dates would be taken
        # by two bookings at once. The lock order is always "listing -> booking",
        # so transactions cannot block each other forever (deadlock).
        listing_id = Booking.objects.values_list('listing_id', flat=True).get(
            pk=booking_id, listing__owner=landlord,
        )
        listing = lock_listing(listing_id)

        # STEP 2. Re-read the booking ALREADY under the lock: while we waited, a neighbouring confirm
        # may have rejected exactly this request, and the status from the first read is stale.
        booking = Booking.objects.select_for_update().get(pk=booking_id)

        _check_transition(
            booking, BookingStatus.CONFIRMED,
            f'Only pending bookings can be confirmed (current status: "{booking.status}").',
        )
        if booking.is_expired:
            raise BookingConflict('Booking request has expired.')
        # A hidden listing (or one of a deactivated owner) cannot be booked, so its pending requests cannot be
        # confirmed either. They are kept: after the listing is public again they can be confirmed.
        # The listing row is locked above (toggle-status takes the same lock with its UPDATE). The owner is
        # re-read with a lock: a plain read could return a stale snapshot of the user row, and deactivation
        # holds that row until it commits. Lock order listing -> user cannot deadlock: nobody takes the user
        # row first and then waits for a listing.
        owner_active = get_user_model().objects.select_for_update().filter(
            pk=listing.owner_id, is_active=True).exists()
        if not (listing.is_active and owner_active):
            raise BookingConflict('Listing is not available for booking.')

        # STEP 3. Confirm, but first check the booking rules in the new status:
        # conflict with another confirmed booking -> 409.
        booking.status = BookingStatus.CONFIRMED
        try:
            booking.full_clean()
        except DjangoValidationError as exc:
            if hasattr(exc, 'error_dict') and _has_dates_taken(exc):
                raise BookingConflict('These dates are already taken by another confirmed booking.')
            raise BookingConflict(' '.join(exc.messages))
        booking.save(update_fields=['status', 'updated_at'])  # without updated_at the modification date is not updated

        # STEP 4. All other pending requests with overlapping dates are rejected automatically:
        # they can no longer be confirmed, and tenants have no reason to wait forever.
        # update() is a single UPDATE for all rows at once. It does NOT call save(), so
        # auto_now does not fire, and updated_at is set manually.
        Booking.objects.filter(listing_id=booking.listing_id, status=BookingStatus.PENDING) \
            .overlapping(booking.start_date, booking.end_date) \
            .exclude(pk=booking.pk) \
            .update(status=BookingStatus.REJECTED, updated_at=timezone.now())
    return booking


def reject_booking(booking_id, landlord):
    """The owner rejects a request."""
    with transaction.atomic():
        # Lock the booking and re-read it: a parallel confirm may have already changed it.
        # A lock on the listing is not needed: rejecting frees the dates and takes nothing.
        booking = Booking.objects.select_for_update().get(pk=booking_id, listing__owner=landlord)

        _check_transition(
            booking, BookingStatus.REJECTED,
            f'Only pending bookings can be rejected (current status: "{booking.status}").',
        )
        booking.status = BookingStatus.REJECTED
        booking.save(update_fields=['status', 'updated_at'])
    return booking


def cancel_booking(booking_id, user):
    """The tenant or the listing owner cancels a booking (the rules differ, see below)."""
    with transaction.atomic():
        # Find the booking for its tenant OR the owner of its listing; anyone else gets DoesNotExist
        # (404 in the view). This read takes no lock on purpose: FOR UPDATE with a join would also lock
        # the listing row, and the lock order everywhere else is "listing -> booking".
        tenant_id, owner_id = (
            Booking.objects.filter(Q(tenant=user) | Q(listing__owner=user), pk=booking_id)
            .values_list('tenant_id', 'listing__owner_id').get()
        )
        cancelled_by = CancelledBy.TENANT if tenant_id == user.pk else CancelledBy.LANDLORD
        # The view lets in anybody with EITHER permission; the one that matches the side is required here, so
        # revoking bookings.change_booking from a dual-role owner also stops cancelling as a landlord.
        needed = 'bookings.add_booking' if cancelled_by == CancelledBy.TENANT else 'bookings.change_booking'
        if not user.has_perm(needed):
            raise PermissionDenied('You do not have permission to perform this action.')

        # Lock the booking row and re-read it: while we were checking, the owner could
        # have confirmed/rejected the booking, and the status from the first read is stale.
        booking = Booking.objects.select_for_update().get(pk=booking_id)

        if cancelled_by == CancelledBy.LANDLORD and booking.status == BookingStatus.PENDING:
            # A request is answered with reject, which does not look like a cancelled stay.
            raise BookingConflict('Use reject for pending requests.')
        _check_transition(
            booking, BookingStatus.CANCELLED,
            f'A booking with status "{booking.status}" cannot be cancelled.',
        )
        today = timezone.localdate()
        if cancelled_by == CancelledBy.LANDLORD:
            # The owner can cancel a confirmed booking only before check-in: on the check-in day
            # or later the guest has already arrived or is on the way.
            if booking.start_date <= today:
                raise BookingConflict('The stay has already started, the booking can no longer be cancelled.')
        # The cancellation deadline (N days before check-in, N from .env, default 1) applies ONLY to
        # a confirmed booking of the TENANT: the landlord already holds the dates and may have turned others down.
        # A pending request can be withdrawn at any time, even an expired one: it holds no dates.
        # cancellation_deadline = start_date - N days; compared with "today" in Berlin time:
        # on the deadline day cancelling is still possible, the next day it is not.
        elif booking.status == BookingStatus.CONFIRMED and today > booking.cancellation_deadline:
            raise BookingConflict(
                f'Cancellation deadline has passed (last day to cancel: {booking.cancellation_deadline}).'
            )
        booking.status = BookingStatus.CANCELLED
        booking.cancelled_by = cancelled_by
        booking.save(update_fields=['status', 'cancelled_by', 'updated_at'])
    return booking

"""Listing service layer: actions on a listing that touch other tables."""
from django.db import transaction
from django.utils import timezone

from apps.bookings.choices.statuses import BookingStatus
from apps.bookings.models import Booking
from apps.listings.models import Listing


def reject_pending_requests(**listing_filter):
    """Rejects every pending request on the listings matching the filter (e.g. listing=..., listing__owner=...).

    One UPDATE for all rows. update() does not call save(), so updated_at is set manually.
    Only pending requests are touched, see set_listing_active for why confirmed bookings stay.
    """
    return Booking.objects.filter(status=BookingStatus.PENDING, **listing_filter).update(
        status=BookingStatus.REJECTED, updated_at=timezone.now(),
    )


def set_listing_active(listing, is_active):
    """Shows or hides a listing; hiding also rejects its pending requests, in the same transaction.

    A hidden listing cannot be booked, so a request waiting for an answer would hang forever
    (confirm_booking refuses it too). Confirmed bookings are NOT touched: they are an obligation to the
    tenant, and hiding a listing must not silently cancel it. The owner can cancel such a booking
    explicitly (PATCH bookings/<id>/cancel/), the tenant is then told who cancelled it.
    """
    with transaction.atomic():
        # Same lock order as bookings.services: the listing first, then its bookings.
        Listing.objects.select_for_update().get(pk=listing.pk)
        listing.is_active = is_active
        # update_fields speeds up the UPDATE, but auto_now fires only for the fields in
        # this list: without 'updated_at' the modification date would not be updated.
        listing.save(update_fields=['is_active', 'updated_at'])
        if not is_active:
            reject_pending_requests(listing=listing)
    return listing

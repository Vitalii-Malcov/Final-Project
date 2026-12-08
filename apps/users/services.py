"""User service: users are deactivated, not deleted.

Listings, bookings and reviews of a deactivated user stay: this is the history of other people's deals.
A user with bookings cannot be deleted anyway (on_delete=PROTECT).

Pending requests on the user's listings are rejected: the listings stop being public, so nobody could
confirm them. Confirmed bookings stay, they are an obligation to the tenant (the owner can cancel them via
the cancel endpoint, see listings.services.set_listing_active).
"""
from django.db import transaction
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.listings.models import Listing
from apps.listings.services import reject_pending_requests
from apps.users.models import User


def deactivate_user(user: User) -> None:
    """Turns off login, revokes all refresh tokens and rejects pending requests on the user's listings."""
    with transaction.atomic():
        # Lock the user's listings first (same order as bookings.services: listing -> booking), so a
        # parallel confirm either finishes before us or sees the deactivated owner.
        list(Listing.objects.select_for_update().filter(owner=user).order_by('pk').values_list('pk', flat=True))
        user.is_active = False
        user.save(update_fields=['is_active'])
        # A deactivated user cannot log in or refresh a token, and the already issued
        # refresh tokens are put on the blacklist so that access disappears immediately.
        for token in OutstandingToken.objects.filter(user=user):
            BlacklistedToken.objects.get_or_create(token=token)
        reject_pending_requests(listing__owner=user)


def activate_user(user: User) -> None:
    """Gives the user the ability to log in again (old tokens stay revoked)."""
    user.is_active = True
    user.save(update_fields=['is_active'])

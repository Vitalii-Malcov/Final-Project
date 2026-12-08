"""User service: users are deactivated, not deleted.

Listings, bookings and reviews of a deactivated user stay: this is the history of other people's deals.
A user with bookings cannot be deleted anyway (on_delete=PROTECT).

Pending requests on the user's listings are kept: confirm_booking refuses them while the owner is inactive,
and they can be confirmed again after the account is activated.
"""
from django.db import transaction
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.users.models import User


def deactivate_user(user: User) -> None:
    """Turns off login and immediately revokes all refresh tokens issued to the user."""
    with transaction.atomic():
        user.is_active = False
        user.save(update_fields=['is_active'])
        # A deactivated user cannot log in or refresh a token, and the already issued
        # refresh tokens are put on the blacklist so that access disappears immediately.
        for token in OutstandingToken.objects.filter(user=user):
            BlacklistedToken.objects.get_or_create(token=token)


def activate_user(user: User) -> None:
    """Gives the user the ability to log in again (old tokens stay revoked)."""
    user.is_active = True
    user.save(update_fields=['is_active'])

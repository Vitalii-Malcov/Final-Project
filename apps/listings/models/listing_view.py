from django.conf import settings
from django.db import models

from apps.core.models import UUIDv7Model


class ListingView(UUIDv7Model):
    """A view of a listing by an authenticated user: one row = one view.

    Every view is stored as history; popularity counts DIFFERENT people
    (see ListingQuerySet.with_stats), so repeated views by one person
    do not inflate it.

    We store events, not a counter views += 1: this way you can see who looked and when,
    and "popularity" is computed as an aggregate. A counter in Listing itself would
    lose views under parallel requests.
    """

    listing = models.ForeignKey('listings.Listing', on_delete=models.CASCADE, related_name='views')
    # Anonymous views are NOT recorded (see ListingDetailView.retrieve), so user is filled in
    # when the row is created. null appears later: SET_NULL keeps the history row when
    # the user is deleted, only without an author. COUNT(DISTINCT user) does not count rows with NULL,
    # so such views are not part of "popularity" (the number of different people).
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='listing_views',
    )
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'listing_views'

    def __str__(self):
        return f'{self.listing_id} @ {self.viewed_at:%Y-%m-%d %H:%M}'

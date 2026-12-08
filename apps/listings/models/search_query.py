from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import UUIDv7Model


class SearchQuery(UUIDv7Model):
    """Search history: one search = one row.

    keyword holds the WHOLE search phrase ("berlin balkon"), not single words. The phrase is normalized:
    lower case and one space between words. "Popular queries" are counted as GROUP BY keyword + COUNT
    over the normalized phrases, so keyword needs an index, and "Berlin  Balkon" and "berlin balkon" fall
    into one group.

    A search may also consist of filters only (city, price, rooms...): then keyword is '' and the filters
    are saved in the nullable columns below (NULL = the filter was not used). city and district are
    normalized like keyword, housing_type is the comma separated list as the filter accepts it.
    At least one criterion is required (search_has_criteria).
    """

    keyword = models.CharField(max_length=255, blank=True, default='', db_index=True)
    city = models.CharField(max_length=100, null=True, blank=True)
    district = models.CharField(max_length=100, null=True, blank=True)
    price_min = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    price_max = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    rooms_min = models.PositiveSmallIntegerField(null=True, blank=True)
    rooms_max = models.PositiveSmallIntegerField(null=True, blank=True)
    housing_type = models.CharField(max_length=100, null=True, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='search_queries',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'search_history'
        ordering = ['-created_at']
        constraints = [
            # An empty search is meaningless: a keyword or at least one filter must be there.
            models.CheckConstraint(
                condition=(
                    ~Q(keyword='')
                    | (Q(city__isnull=False) & ~Q(city=''))
                    | (Q(district__isnull=False) & ~Q(district=''))
                    | Q(price_min__isnull=False)
                    | Q(price_max__isnull=False)
                    | Q(rooms_min__isnull=False)
                    | Q(rooms_max__isnull=False)
                    | (Q(housing_type__isnull=False) & ~Q(housing_type=''))
                ),
                name='search_has_criteria',
            ),
            models.CheckConstraint(
                condition=((Q(price_min__isnull=True) | Q(price_min__gte=0))
                           & (Q(price_max__isnull=True) | Q(price_max__gte=0))),
                name='search_prices_non_negative',
            ),
            # Same range as Listing.rooms and the rooms filters.
            models.CheckConstraint(
                condition=((Q(rooms_min__isnull=True) | Q(rooms_min__range=(1, 50)))
                           & (Q(rooms_max__isnull=True) | Q(rooms_max__range=(1, 50)))),
                name='search_rooms_1_50',
            ),
        ]

    def __str__(self):
        return self.keyword or self.city or self.district or str(self.pk)

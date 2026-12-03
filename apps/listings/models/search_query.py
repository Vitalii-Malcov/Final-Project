from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import UUIDv7Model


class SearchQuery(UUIDv7Model):
    """Search history: one search = one row.

    В keyword хранится ВСЯ поисковая фраза целиком ("berlin balkon"), а не отдельные слова.
    Фраза нормализуется: нижний регистр и один пробел между словами. "Popular queries" считаются
    как GROUP BY keyword + COUNT по нормализованным фразам, поэтому keyword нужен индекс,
    а "Berlin  Balkon" и "berlin balkon" попадают в одну группу.
    """

    keyword = models.CharField(max_length=255, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='search_queries',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'search_history'
        ordering = ['-created_at']
        constraints = [
            # An empty word in the search history is meaningless and would spoil the "popular queries".
            models.CheckConstraint(condition=~Q(keyword=''), name='search_keyword_not_empty'),
        ]

    def __str__(self):
        return self.keyword

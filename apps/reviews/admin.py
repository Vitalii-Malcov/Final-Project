from django.contrib import admin

from apps.reviews.models import Review


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    # author и listing — свойства модели (берутся из брони), в админке их можно показывать.
    list_display = ('listing', 'author', 'rating', 'created_at')
    list_filter = ('rating',)
    raw_id_fields = ('booking',)
    list_select_related = ('booking__listing', 'booking__tenant')

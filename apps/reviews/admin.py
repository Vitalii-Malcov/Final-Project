from django.contrib import admin

from apps.reviews.models import Review


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    # Read-only: a review is written through the API after the booking is checked (the stay took place,
    # the author is the tenant of the booking), so that the admin does not bypass the rules.
    # author and listing are model properties (taken from the booking), they can be shown in the admin.
    list_display = ('listing', 'author', 'rating', 'created_at')
    list_filter = ('rating',)
    list_select_related = ('booking__listing', 'booking__tenant')
    readonly_fields = ('booking', 'rating', 'comment', 'created_at', 'updated_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

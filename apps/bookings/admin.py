from django.contrib import admin

from apps.bookings.models import Booking


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    # Read-only: the status changes only via the API and the service, so the admin does not bypass the rules
    # (status transitions, date overlaps, locks).
    list_display = ('listing', 'tenant', 'start_date', 'end_date', 'price_per_night', 'total_price', 'status')
    list_filter = ('status',)
    list_select_related = ('listing', 'tenant')
    readonly_fields = (
        'listing', 'tenant', 'start_date', 'end_date', 'price_per_night', 'status',
        'created_at', 'updated_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

from django.contrib import admin

from apps.reviews.models import Review


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    # Только чтение: отзыв пишется через API после проверки брони (проживание состоялось,
    # автор — арендатор брони), чтобы админка не обходила правила.
    # author и listing — свойства модели (берутся из брони), в админке их можно показывать.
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

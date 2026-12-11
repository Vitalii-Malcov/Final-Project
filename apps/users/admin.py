from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from apps.users.models import User
from apps.users.services import activate_user, deactivate_user


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """We inherit the standard UserAdmin so that the password is hashed in the admin (the creation
    form and a separate password change form) and not entered as plain text.
    We override only the fields: we have no username, login is by email."""

    ordering = ('email',)
    list_display = ('email', 'first_name', 'last_name', 'roles_display', 'is_staff', 'is_active')
    list_filter = ('is_staff', 'is_active')
    search_fields = ('email', 'first_name', 'last_name', 'phone')
    actions = ('deactivate_users', 'activate_users')
    # is_active is read-only: a checkbox in the form would bypass deactivate_user and the revocation of
    # refresh tokens. The status is changed with the "Deactivate" / "Activate" actions.
    readonly_fields = ('is_active',)

    # Users are deactivated, not deleted: listings, bookings and reviews stay.
    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description='Деактивировать')
    def deactivate_users(self, request, queryset):
        for user in queryset:
            deactivate_user(user)
        self.message_user(request, f'Деактивировано пользователей: {queryset.count()}.')

    @admin.action(description='Активировать')
    def activate_users(self, request, queryset):
        for user in queryset:
            activate_user(user)
        self.message_user(request, f'Активировано пользователей: {queryset.count()}.')

    # Roles are groups. In the list we show them in one column, and prefetch_related
    # takes the groups of all users on the page in one query (no N+1).
    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('groups')

    @admin.display(description='Роли')
    def roles_display(self, obj):
        return ', '.join(obj.roles) or '—'

    # Editing: the groups are already in the "Permissions" block (the groups field).
    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        ('Личные данные', {'fields': ('first_name', 'last_name', 'phone')}),
        ('Права', {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Даты', {'fields': ('last_login', 'date_joined')}),
    )
    # The "Add user" form: password1/password2 is the pair "password + repeat".
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'first_name', 'last_name', 'phone', 'groups', 'password1', 'password2'),
        }),
    )

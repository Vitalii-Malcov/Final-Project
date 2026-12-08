from rest_framework.permissions import SAFE_METHODS, BasePermission

# Protection level 2. The middleware has already made sure the token is valid; here we decide
# WHETHER this user MAY perform the action.
#
# Roles are Django groups, and permissions are standard model permissions on the groups
# (granted by migration users/0002). We check a SPECIFIC PERMISSION via user.has_perm(),
# not the group name and not a field: this way an administrator can take a permission away from a group in the admin,
# and it takes effect immediately. The user is loaded from the DB by the token, not from the 'roles' claim
# in the token itself: otherwise a change of groups would only take effect after 30 minutes,
# while the old access token is alive.
#
# has_perm: always True for a superuser, always False for an inactive user.

LISTING_WRITE_PERMS = {
    'POST': 'listings.add_listing',
    'PUT': 'listings.change_listing',
    'PATCH': 'listings.change_listing',
    'DELETE': 'listings.delete_listing',
}


class HasPerm(BasePermission):
    """Base: needs a permission that depends on the HTTP method.

    perms        — dict "method -> permission code"; the key '*' fits any method.
    open_to_read — True: safe methods (GET/HEAD/OPTIONS) are allowed for everyone, including anonymous users.
    A method without a permission in the dict is forbidden (safer than allowed by oversight).
    """

    perms = {}
    open_to_read = False
    message = 'You do not have permission to perform this action.'

    def has_permission(self, request, view):
        if self.open_to_read and request.method in SAFE_METHODS:
            return True
        user = request.user
        if not (user and user.is_authenticated):
            return False
        perm = self.perms.get(request.method, self.perms.get('*'))
        return perm is not None and user.has_perm(perm)


class IsLandlord(HasPerm):
    """Landlord: may publish listings (listings.add_listing)."""

    perms = {'*': 'listings.add_listing'}
    message = 'You need the permission to manage listings (landlord role).'


class IsTenant(HasPerm):
    """Tenant: may book (bookings.add_booking)."""

    perms = {'*': 'bookings.add_booking'}
    message = 'You need the permission to make bookings (tenant role).'


class CanManageBookings(HasPerm):
    """Confirming/rejecting requests and the list of requests: bookings.change_booking."""

    perms = {'*': 'bookings.change_booking'}
    message = 'You need the permission to manage booking requests (landlord role).'


class IsTenantOrCanManageBookings(BasePermission):
    """Cancelling a booking: the tenant (bookings.add_booking) or the landlord (bookings.change_booking).

    Which side the user is on for a given booking is decided by the service; this class only
    lets in users who can be either of them.
    """

    message = 'You need the permission to make or manage bookings (tenant or landlord role).'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated
                    and (user.has_perm('bookings.add_booking') or user.has_perm('bookings.change_booking')))


class IsTenantOrReadOnly(HasPerm):
    """Anyone may read; leaving a review requires reviews.add_review."""

    perms = {'POST': 'reviews.add_review'}
    open_to_read = True
    message = 'You need the permission to write reviews (tenant role).'


class IsLandlordOrReadOnly(HasPerm):
    """Anyone may read; creating a listing requires listings.add_listing."""

    perms = LISTING_WRITE_PERMS
    open_to_read = True
    message = 'You need the permission to manage listings (landlord role).'


class IsOwnerOrReadOnly(HasPerm):
    """Anyone may read; changing/deleting needs the permission for the action AND ownership of the object.

    Two independent checks: has_permission — "does the user have the right for such an
    action at all" (change_listing / delete_listing), has_object_permission — "is this
    THEIR object". The permission alone is not enough: otherwise any landlord could edit other people's listings.

    has_object_permission is called by DRF only in get_object(), that is when the
    object has already been found. We compare by owner_id, not obj.owner: this way no
    extra SQL query for the owner is needed.
    """

    perms = LISTING_WRITE_PERMS
    open_to_read = True
    message = 'You need the permission to manage listings (landlord role).'

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True
        if obj.owner_id != request.user.id:
            # The class instance is created for every request, so changing message is safe:
            # the response honestly says which of the two checks failed.
            self.message = 'Only the owner can modify this object.'
            return False
        return True

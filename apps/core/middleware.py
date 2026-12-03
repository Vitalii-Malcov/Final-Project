from django.http import JsonResponse
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication

API_PREFIX = '/api/v1/'

# Public paths: without them nobody could register or log in without a token.
PUBLIC_PATHS = {
    'auth/register/',
    'auth/login/',
    'auth/refresh/',
}

# Private paths closed even for reading (GET): this is data of a specific person.
PRIVATE_EXACT_PATHS = {
    'auth/me/',
    'auth/logout/',
    'listings/my/',
    'listings/searches/my/',
}
PRIVATE_PREFIXES = ('bookings/',)  # bookings/, bookings/<id>/, bookings/requests/ ...

# Methods that change nothing. Everything else (POST/PUT/PATCH/DELETE) changes data.
SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS'}


class JWTProtectedRoutesMiddleware:
    """Protection level 1: "is there a valid token at all".

    Works BEFORE the request reaches the view and cuts off anonymous users on private
    routes and on any request that changes data. Who exactly may perform the action
    (tenant / landlord / owner) is decided by level 2: permission_classes in DRF.
    This split is "the entrance of the building" (middleware) and "the key to a specific room"
    (permissions).
    """

    def __init__(self, get_response):
        # Django creates the middleware once at startup and passes the next
        # handler in the chain.
        self.get_response = get_response
        self.jwt_auth = JWTAuthentication()

    def __call__(self, request):
        if self._requires_token(request):
            try:
                # Returns None if there is no Authorization header; raises an exception
                # if the token is expired, forged, is a refresh instead of an access token
                # or the user is deleted/deactivated.
                result = self.jwt_auth.authenticate(request)
            except AuthenticationFailed:  # InvalidToken is its subclass
                return self._unauthorized('Token is invalid or expired.')

            if result is None:
                return self._unauthorized('Authentication credentials were not provided.')

        return self.get_response(request)

    @staticmethod
    def _requires_token(request):
        """Whether this request needs a token."""
        # The admin and everything outside /api/v1/ is not our zone: the admin has its own session protection.
        if not request.path.startswith(API_PREFIX):
            return False

        relative = request.path[len(API_PREFIX):]

        if relative in PUBLIC_PATHS:
            return False

        if relative in PRIVATE_EXACT_PATHS or relative.startswith(PRIVATE_PREFIXES):
            return True

        # Any data change requires a token. It is also a safety net: if
        # we forget to close a new POST route, it still will not be anonymous.
        return request.method not in SAFE_METHODS

    @staticmethod
    def _unauthorized(message):
        response = JsonResponse({'detail': message}, status=401)
        response['WWW-Authenticate'] = 'Bearer'  # by the HTTP standard a 401 announces the authorization scheme
        return response

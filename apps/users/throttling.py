"""Rate limits for the auth endpoints (brute force and mass registration protection).

Only the throttle for login by email is written here; the other limits use DRF's ScopedRateThrottle with
the scopes from settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'].
"""
import hashlib
from collections.abc import Mapping

from rest_framework.throttling import SimpleRateThrottle


class LoginEmailThrottle(SimpleRateThrottle):
    """Limits login attempts per email address, whatever the client IP is.

    The IP limit alone does not stop an attacker who guesses one password list against one account from
    many addresses. The key is the normalized email from the request body (the same normalization as in
    LoginSerializer: lower case); a request without a usable email is not limited here, it fails validation anyway.
    """

    scope = 'login_email'

    def get_cache_key(self, request, view):
        data = request.data
        email = data.get('email') if isinstance(data, Mapping) else None
        if not isinstance(email, str) or not email.strip():
            return None  # None = this throttle does not apply
        # A hash keeps the cache key short and free of special characters, and the address out of the cache.
        ident = hashlib.sha256(email.strip().lower().encode()).hexdigest()
        return self.cache_format % {'scope': self.scope, 'ident': ident}

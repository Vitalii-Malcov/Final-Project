"""Rate limits for the auth endpoints (brute force and mass registration protection).

Only the throttle for login by email is written here; the other limits use DRF's ScopedRateThrottle with
the scopes from settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'].
"""
import hashlib
from collections.abc import Mapping

from django.contrib.auth import get_user_model

from rest_framework.throttling import SimpleRateThrottle


class LoginEmailThrottle(SimpleRateThrottle):
    """Limits login attempts per email address, whatever the client IP is.

    The IP limit alone does not stop an attacker who guesses one password list against one account from
    many addresses. The key is the account matching the email from the request body (looked up the same way as
    the login does, lower case); a request without a usable email is not limited here, it fails validation anyway.
    """

    scope = 'login_email'

    def get_cache_key(self, request, view):
        data = request.data
        email = data.get('email') if isinstance(data, Mapping) else None
        if not isinstance(email, str) or not email.strip():
            return None  # None = this throttle does not apply
        email = email.strip().lower()
        # The key follows the ACCOUNT, not the spelling: MySQL's default collation is accent- and case-insensitive,
        # so "üser@x.com" logs in as "user@x.com". Keying by the typed text would let an attacker rotate such
        # spellings and dodge the limit. For an existing account the key is its id; for an unknown address
        # (nothing to protect) it is a hash of the text. A hash keeps the cache key short and free of special
        # characters, and the address out of the cache.
        account_id = get_user_model().objects.filter(email=email).values_list('pk', flat=True).first()
        ident = f'user-{account_id}' if account_id else hashlib.sha256(email.encode()).hexdigest()
        return self.cache_format % {'scope': self.scope, 'ident': ident}

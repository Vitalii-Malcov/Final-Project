from unittest import mock, skipUnless

from django.conf import settings
from django.db import connection
from django.contrib.auth.models import Group
from django.test import override_settings
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import AccessToken

from apps.core.tests import API, PASSWORD, BaseAPITestCase, client_for, make_user
from apps.users.choices.roles import Role
from apps.users.models import User

REGISTER = f'{API}auth/register/'
LOGIN = f'{API}auth/login/'
REFRESH = f'{API}auth/refresh/'
LOGOUT = f'{API}auth/logout/'
ME = f'{API}auth/me/'


def register_payload(**overrides):
    data = {'first_name': 'Anna', 'last_name': 'Berg', 'email': 'anna@example.com', 'phone': '+491234',
            'roles': ['tenant'], 'password': PASSWORD, 're_password': PASSWORD}
    data.update(overrides)
    return data


class UserManagerTests(BaseAPITestCase):
    def test_create_user_lowercases_email_and_hashes_password(self):
        user = User.objects.create_user('Bob@Example.COM', 'secret-pass-1', first_name='B', last_name='B')
        self.assertEqual(user.email, 'bob@example.com')
        self.assertNotEqual(user.password, 'secret-pass-1')       # not plain text in the DB
        self.assertTrue(user.check_password('secret-pass-1'))
        self.assertFalse(user.is_staff or user.is_superuser)

    def test_create_user_requires_email(self):
        with self.assertRaises(ValueError):
            User.objects.create_user('', 'x')

    def test_create_superuser(self):
        admin = User.objects.create_superuser('root@example.com', 'secret-pass-1', first_name='R', last_name='R')
        self.assertTrue(admin.is_staff and admin.is_superuser)
        # A superuser is in no groups, but has_perm is always True for them.
        self.assertTrue(admin.has_perm('listings.add_listing') and admin.has_perm('bookings.add_booking'))

    def test_create_superuser_rejects_wrong_flags(self):
        with self.assertRaises(ValueError):
            User.objects.create_superuser('r@example.com', 'x', is_staff=False)

    def test_primary_key_is_uuid7(self):
        user = make_user('uuid@example.com')
        self.assertEqual(user.pk.version, 7)


class RegisterTests(BaseAPITestCase):
    def test_register_without_token_returns_201(self):
        # The main trap of the stage: the view has an explicit AllowAny, otherwise the default IsAuthenticated would give 401.
        response = APIClient().post(REGISTER, register_payload(), format='json')
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['email'], 'anna@example.com')
        self.assertEqual(body['roles'], ['tenant'])
        self.assertNotIn('role', body)
        self.assertNotIn('password', body)
        self.assertNotIn('re_password', body)

    def test_register_with_garbage_token_still_works(self):
        response = APIClient().post(REGISTER, register_payload(), format='json', HTTP_AUTHORIZATION='Bearer garbage')
        self.assertEqual(response.status_code, 201)

    def test_email_is_stored_lowercase_and_password_hashed(self):
        self.client.post(REGISTER, register_payload(email='Anna.B@Example.COM'), format='json')
        user = User.objects.get(email='anna.b@example.com')
        self.assertTrue(user.check_password(PASSWORD))
        self.assertNotEqual(user.password, PASSWORD)

    def test_each_role_and_both_roles_can_register(self):
        cases = (['tenant'], ['landlord'], ['tenant', 'landlord'])
        for i, roles in enumerate(cases):
            with self.subTest(roles=roles):
                r = self.client.post(REGISTER, register_payload(email=f'r{i}@example.com', roles=roles), format='json')
                self.assertEqual((r.status_code, r.json()['roles']), (201, sorted(roles)))
                self.assertEqual(User.objects.get(email=f'r{i}@example.com').roles, sorted(roles))

    def test_roles_default_to_tenant_and_duplicates_are_collapsed(self):
        payload = register_payload()
        payload.pop('roles')
        self.assertEqual(self.client.post(REGISTER, payload, format='json').json()['roles'], ['tenant'])
        r = self.client.post(REGISTER, register_payload(email='d@example.com', roles=['landlord', 'landlord']), format='json')
        self.assertEqual(r.json()['roles'], ['landlord'])

    def test_roles_are_groups_with_permissions(self):
        self.client.post(REGISTER, register_payload(roles=['landlord']), format='json')
        user = User.objects.get(email='anna@example.com')
        self.assertEqual(list(user.groups.values_list('name', flat=True)), ['landlord'])
        self.assertTrue(user.has_perm('listings.add_listing'))
        self.assertFalse(user.has_perm('bookings.add_booking'))

    def test_duplicate_email_is_rejected_case_insensitively(self):
        self.client.post(REGISTER, register_payload(), format='json')
        response = self.client.post(REGISTER, register_payload(email='ANNA@example.com'), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('email', response.json())

    def test_passwords_must_match(self):
        response = self.client.post(REGISTER, register_payload(re_password='different-pass-1'), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('re_password', response.json())

    def test_weak_passwords_are_rejected(self):
        for weak in ('12345678', 'password', 'short1', 'anna@example.com'):
            with self.subTest(password=weak):
                response = self.client.post(REGISTER, register_payload(password=weak, re_password=weak), format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn('password', response.json())

    def test_invalid_roles_and_missing_fields(self):
        for bad in (['admin'], [], 'tenant', ['tenant', 'admin']):
            with self.subTest(roles=bad):
                r = self.client.post(REGISTER, register_payload(roles=bad), format='json')
                self.assertEqual(r.status_code, 400)
                self.assertIn('roles', r.json())
        self.assertFalse(User.objects.exists())
        for field in ('first_name', 'last_name', 'email', 'password', 're_password'):
            with self.subTest(missing=field):
                payload = register_payload()
                payload.pop(field)
                self.assertEqual(self.client.post(REGISTER, payload, format='json').status_code, 400)

    def test_invalid_email_format(self):
        self.assertEqual(self.client.post(REGISTER, register_payload(email='not-an-email'), format='json').status_code, 400)

    def test_cannot_register_as_staff(self):
        # Extra fields in the body are ignored: permissions cannot be obtained via registration.
        self.client.post(REGISTER, register_payload(is_staff=True, is_superuser=True), format='json')
        user = User.objects.get(email='anna@example.com')
        self.assertFalse(user.is_staff or user.is_superuser)


class LoginTests(BaseAPITestCase):
    def setUp(self):
        self.user = make_user('login@example.com', Role.LANDLORD)

    def test_login_without_token_returns_tokens_and_user(self):
        response = APIClient().post(LOGIN, {'email': 'login@example.com', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual({'access', 'refresh', 'user'}, set(body))
        self.assertEqual((body['user']['email'], body['user']['roles']), ('login@example.com', ['landlord']))
        self.assertNotIn('password', body['user'])

    def test_roles_are_in_token_payload(self):
        self.user.add_roles(Role.TENANT)
        body = self.client.post(LOGIN, {'email': 'login@example.com', 'password': PASSWORD}, format='json').json()
        self.assertEqual(AccessToken(body['access'])['roles'], ['landlord', 'tenant'])
        self.assertNotIn('role', AccessToken(body['access']))

    def test_email_is_case_insensitive(self):
        response = self.client.post(LOGIN, {'email': 'LOGIN@Example.com', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 200)

    def test_wrong_password_and_unknown_user(self):
        for creds in ({'email': 'login@example.com', 'password': 'wrong'},
                      {'email': 'nobody@example.com', 'password': PASSWORD}):
            with self.subTest(creds=creds):
                self.assertEqual(self.client.post(LOGIN, creds, format='json').status_code, 401)

    def test_inactive_user_cannot_login(self):
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.client.post(LOGIN, {'email': 'login@example.com', 'password': PASSWORD}, format='json').status_code, 401)

    def test_missing_fields(self):
        self.assertEqual(self.client.post(LOGIN, {'email': 'login@example.com'}, format='json').status_code, 400)


class MeTests(BaseAPITestCase):
    def test_me_returns_current_user(self):
        user = make_user('me@example.com')
        body = client_for(user).get(ME).json()
        self.assertEqual((body['email'], body['id']), ('me@example.com', str(user.pk)))
        self.assertNotIn('password', body)

    def test_me_requires_token(self):
        self.assertEqual(APIClient().get(ME).status_code, 401)


class RefreshAndLogoutTests(BaseAPITestCase):
    def setUp(self):
        self.user = make_user('tok@example.com')
        self.tokens = self.client.post(LOGIN, {'email': 'tok@example.com', 'password': PASSWORD}, format='json').json()

    def test_refresh_without_access_token_rotates_refresh(self):
        response = APIClient().post(REFRESH, {'refresh': self.tokens['refresh']}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.json())
        self.assertNotEqual(response.json()['refresh'], self.tokens['refresh'])  # ROTATE_REFRESH_TOKENS

    def test_old_refresh_is_blacklisted_after_rotation(self):
        APIClient().post(REFRESH, {'refresh': self.tokens['refresh']}, format='json')
        again = APIClient().post(REFRESH, {'refresh': self.tokens['refresh']}, format='json')
        self.assertEqual(again.status_code, 401)  # BLACKLIST_AFTER_ROTATION

    def test_refresh_with_garbage_is_401(self):
        self.assertEqual(self.client.post(REFRESH, {'refresh': 'garbage'}, format='json').status_code, 401)

    def test_logout_blacklists_refresh(self):
        client = client_for(self.user)
        self.assertEqual(client.post(LOGOUT, {'refresh': self.tokens['refresh']}, format='json').status_code, 204)
        self.assertEqual(BlacklistedToken.objects.count(), 1)
        self.assertEqual(APIClient().post(REFRESH, {'refresh': self.tokens['refresh']}, format='json').status_code, 401)

    def test_logout_twice_is_400(self):
        client = client_for(self.user)
        client.post(LOGOUT, {'refresh': self.tokens['refresh']}, format='json')
        self.assertEqual(client.post(LOGOUT, {'refresh': self.tokens['refresh']}, format='json').status_code, 400)

    def test_logout_with_someone_elses_refresh_is_403(self):
        other = make_user('other@example.com')
        other_tokens = self.client.post(LOGIN, {'email': 'other@example.com', 'password': PASSWORD}, format='json').json()
        response = client_for(self.user).post(LOGOUT, {'refresh': other_tokens['refresh']}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(BlacklistedToken.objects.count(), 0)  # another session is untouched
        self.assertTrue(other.is_active)

    def test_logout_validation(self):
        client = client_for(self.user)
        self.assertEqual(client.post(LOGOUT, {}, format='json').status_code, 400)
        self.assertEqual(client.post(LOGOUT, {'refresh': 'garbage'}, format='json').status_code, 400)

    def test_logout_requires_access_token(self):
        response = APIClient().post(LOGOUT, {'refresh': self.tokens['refresh']}, format='json')
        self.assertEqual(response.status_code, 401)


ME_ROLES = f'{API}auth/me/roles/'


class MyRolesTests(BaseAPITestCase):
    def setUp(self):
        self.user = make_user('tenant@example.com', Role.TENANT)

    def test_add_role_is_idempotent(self):
        client = client_for(self.user)
        for _ in range(2):  # a repeated request does not break and does not duplicate the group
            response = client.post(ME_ROLES, {'role': 'landlord'}, format='json')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['roles'], ['landlord', 'tenant'])
        self.assertEqual(self.user.groups.count(), 2)
        self.assertEqual(client.get(ME).json()['roles'], ['landlord', 'tenant'])

    def test_adding_a_role_grants_its_permissions_immediately(self):
        self.assertFalse(User.objects.get(pk=self.user.pk).has_perm('listings.add_listing'))
        client_for(self.user).post(ME_ROLES, {'role': 'landlord'}, format='json')
        self.assertTrue(User.objects.get(pk=self.user.pk).has_perm('listings.add_listing'))

    def test_invalid_or_missing_role_is_rejected(self):
        client = client_for(self.user)
        for body in ({'role': 'admin'}, {'role': ''}, {}, {'role': ['landlord']}):
            with self.subTest(body=body):
                self.assertEqual(client.post(ME_ROLES, body, format='json').status_code, 400)
        self.assertEqual(self.user.roles, ['tenant'])

    def test_requires_authentication(self):
        self.assertEqual(APIClient().post(ME_ROLES, {'role': 'landlord'}, format='json').status_code, 401)

    def test_user_cannot_add_role_to_someone_else(self):
        other = make_user('other@example.com', Role.TENANT)
        client_for(self.user).post(ME_ROLES, {'role': 'landlord', 'id': str(other.pk), 'email': other.email}, format='json')
        self.assertEqual(other.roles, ['tenant'])


class AdminRolesTests(BaseAPITestCase):
    """In the admin the roles are visible in the user list and are chosen on creation (the groups field)."""

    def setUp(self):
        self.admin = User.objects.create_superuser('root@example.com', PASSWORD, first_name='R', last_name='R')
        self.client.force_login(self.admin)

    def test_changelist_shows_roles(self):
        make_user('both@example.com', [Role.TENANT, Role.LANDLORD])
        response = self.client.get('/admin/users/user/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'landlord, tenant')

    def test_add_form_saves_groups(self):
        response = self.client.post('/admin/users/user/add/', {
            'email': 'new@example.com', 'first_name': 'N', 'last_name': 'U', 'phone': '',
            'groups': [Group.objects.get(name='landlord').pk], 'password1': PASSWORD, 'password2': PASSWORD,
        })
        self.assertEqual(response.status_code, 302, getattr(response, 'context', None) and response.context['adminform'].form.errors)
        self.assertEqual(User.objects.get(email='new@example.com').roles, ['landlord'])


class ThrottlingTests(BaseAPITestCase):
    """Rate limits of the auth endpoints. The cache is emptied before every test (see ClearCacheMixin)."""

    def setUp(self):
        self.user = make_user('rate@example.com')

    def login(self, email='rate@example.com', password=PASSWORD):
        return APIClient().post(LOGIN, {'email': email, 'password': password}, format='json')

    def test_eleventh_login_for_one_email_in_a_minute_is_429(self):
        for attempt in range(10):
            self.assertEqual(self.login(password='wrong').status_code, 401, attempt)
        response = self.login()  # even the right password is refused now
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)
        self.assertGreater(int(response['Retry-After']), 0)
        self.assertIn('throttled', response.json()['detail'])

    def test_email_limit_ignores_case_and_spaces_but_not_other_emails(self):
        for email in ('rate@example.com', 'RATE@example.com', ' Rate@Example.com ') * 3 + ('rate@example.com',):
            self.assertEqual(self.login(email, 'wrong').status_code, 401)
        self.assertEqual(self.login('Rate@example.com').status_code, 429)
        make_user('other@example.com')
        self.assertEqual(self.login('other@example.com').status_code, 200)  # another address is not affected

    @skipUnless(connection.vendor == 'mysql', 'accent-insensitive matching is a MySQL collation property')
    def test_accent_variants_of_an_email_share_the_account_limit(self):
        # MySQL's collation treats "rate@" and "ráte@" as the same account; the limit must follow the account.
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'login_ip': '1000/min'}):
            for variant in ['rate@example.com', 'ráte@example.com', 'râte@example.com', 'rãte@example.com'] * 3:
                self.login(variant, 'wrong')
            self.assertEqual(self.login('rate@example.com').status_code, 429)

    def test_login_without_usable_email_is_not_limited_by_email(self):
        # The IP limit is raised so that only the email limit is under test.
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'login_ip': '1000/min'}):
            for body in ({}, {'email': ''}, {'email': 5}, {'email': None}):
                for _ in range(12):
                    self.assertEqual(APIClient().post(LOGIN, body, format='json').status_code, 400)

    def test_login_ip_limit_counts_all_emails(self):
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'login_ip': '3/min'}):
            for number in range(3):
                self.assertEqual(self.login(f'nobody{number}@example.com', 'x').status_code, 401)
            self.assertEqual(self.login('nobody9@example.com', 'x').status_code, 429)

    def test_register_is_limited(self):
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'register': '2/hour'}):
            for number in range(2):
                response = APIClient().post(REGISTER, register_payload(email=f'new{number}@example.com'), format='json')
                self.assertEqual(response.status_code, 201)
            response = APIClient().post(REGISTER, register_payload(email='new9@example.com'), format='json')
            self.assertEqual(response.status_code, 429)
            self.assertIn('Retry-After', response)

    def test_refresh_is_limited(self):
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'refresh': '2/min'}):
            for _ in range(2):
                self.assertEqual(APIClient().post(REFRESH, {'refresh': 'garbage'}, format='json').status_code, 401)
            self.assertEqual(APIClient().post(REFRESH, {'refresh': 'garbage'}, format='json').status_code, 429)

    def test_other_endpoints_are_not_throttled(self):
        client = client_for(self.user)
        for _ in range(60):
            self.assertEqual(client.get(ME).status_code, 200)

    def test_cache_is_cleared_between_tests(self):
        # Runs after the tests above in any order: a fresh test starts with fresh counters.
        for _ in range(10):
            self.assertEqual(self.login(password='wrong').status_code, 401)

    # ---- client IP: isolation, X-Forwarded-For handling

    def login_from(self, remote_addr, email='nobody@example.com', **extra):
        return APIClient().post(LOGIN, {'email': email, 'password': 'x'}, format='json',
                                REMOTE_ADDR=remote_addr, **extra)

    def test_different_ips_have_separate_counters(self):
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'login_ip': '2/min'}):
            for number in range(2):
                self.assertEqual(self.login_from('10.0.0.1', f'a{number}@example.com').status_code, 401)
            self.assertEqual(self.login_from('10.0.0.1', 'a9@example.com').status_code, 429)
            self.assertEqual(self.login_from('10.0.0.2', 'b0@example.com').status_code, 401)  # another client

    def test_x_forwarded_for_is_ignored_without_a_proxy(self):
        # Local runs (NUM_PROXIES=0): the header is client-controlled, so it must not change the identity.
        self.assertEqual(settings.REST_FRAMEWORK['NUM_PROXIES'], 0)
        with mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'login_ip': '2/min'}):
            codes = [self.login_from('10.0.0.1', f'c{n}@example.com', HTTP_X_FORWARDED_FOR=f'66.66.66.{n}').status_code
                     for n in range(3)]
        self.assertEqual(codes, [401, 401, 429])

    def test_behind_nginx_only_the_proxy_appended_address_counts(self):
        # NUM_PROXIES=1 (production): DRF uses the LAST address of the header, the one Nginx wrote.
        # A fake first part sent by the client cannot give it a fresh counter.
        rest = {**settings.REST_FRAMEWORK, 'NUM_PROXIES': 1}
        with override_settings(REST_FRAMEWORK=rest),                 mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, {'login_ip': '2/min'}):
            codes = [self.login_from('172.18.0.5', f'd{n}@example.com',
                                     HTTP_X_FORWARDED_FOR=f'fake-{n}, 203.0.113.7').status_code for n in range(3)]
            other = self.login_from('172.18.0.5', 'e@example.com', HTTP_X_FORWARDED_FOR='203.0.113.8')
        self.assertEqual(codes, [401, 401, 429])
        self.assertEqual(other.status_code, 401)  # a different real client behind the same Nginx

    def test_email_limit_can_lock_out_the_owner_of_the_email_for_the_window(self):
        # Known trade-off, documented in the README: the email limit counts everybody's attempts, so an attacker
        # can make the real user wait up to a minute (the IP limit and Nginx keep this cheap to repeat only slowly).
        for _ in range(10):
            self.login_from('198.51.100.1', 'rate@example.com')
        response = APIClient().post(LOGIN, {'email': 'rate@example.com', 'password': PASSWORD}, format='json',
                                    REMOTE_ADDR='192.0.2.9')
        self.assertEqual(response.status_code, 429)

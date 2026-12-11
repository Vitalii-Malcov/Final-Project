"""Regression tests for the findings of the independent code review (03.12.2026).

Each class pins down one problem that was found. The concurrency tests run on a real MySQL
(the transactions really commit), like the existing ConcurrentConfirmTests.
"""
import importlib
import os
import threading
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group
from django.core.exceptions import ImproperlyConfigured
from django.db import connection, connections
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import AccessToken

from apps.bookings.choices.statuses import BookingStatus
from apps.bookings.models import Booking
from apps.core.tests import (
    API,
    PASSWORD,
    BaseAPITestCase,
    BaseAPITransactionTestCase,
    client_for,
    make_booking,
    make_listing,
    make_review,
    make_user,
)
from apps.listings.models import Listing, ListingView
from apps.users.choices.roles import Role
from apps.users.models import User
from apps.users.serializers import RegisterSerializer
from apps.users.services import activate_user, deactivate_user

LISTINGS = f'{API}listings/'
BOOKINGS = f'{API}bookings/'
LOGIN = f'{API}auth/login/'
REFRESH = f'{API}auth/refresh/'
ME = f'{API}auth/me/'


def future_day(offset):
    """A date `offset` days from today: fixed far-future dates fall outside BOOKING_MAX_ADVANCE_DAYS."""
    return (timezone.localdate() + timedelta(days=offset)).isoformat()


def login(email):
    return APIClient().post(LOGIN, {'email': email, 'password': PASSWORD}, format='json')


# ------------------------------------------------- 2.3 deactivated landlord

class DeactivatedOwnerVisibilityTests(BaseAPITestCase):
    def setUp(self):
        self.landlord = make_user('owner@example.com', Role.LANDLORD)
        self.tenant = make_user('guest@example.com')
        self.visible = make_listing(self.landlord, title='Visible flat', description='Unique visible flat text here.')
        self.hidden_by_owner = make_listing(self.landlord, title='Hidden by owner', is_active=False)
        self.other = make_listing(make_user('other@example.com', Role.LANDLORD), title='Other landlord flat')
        self.anon = APIClient()

    def ids(self, path):
        body = self.anon.get(path).json()
        return {item['id'] for item in body['results']}

    def test_listings_of_deactivated_owner_are_hidden(self):
        # The booking and the review exist before deactivation: they must be preserved.
        booking = make_booking(self.visible, self.tenant, -10, -7, BookingStatus.CONFIRMED)
        make_review(self.visible, self.tenant, 5)
        view_before = ListingView.objects.count()
        bookings_before = Booking.objects.filter(listing=self.visible).count()  # including the booking behind the review
        self.assertIn(str(self.visible.pk), self.ids(LISTINGS))

        deactivate_user(self.landlord)

        # Public list, filters, search, popular listings.
        for path in (LISTINGS, f'{LISTINGS}?city=Berlin', f'{LISTINGS}?price_min=1&order_by=price',
                     f'{LISTINGS}?housing_type=apartment', f'{LISTINGS}popular/'):
            with self.subTest(path=path):
                found = self.ids(path)
                self.assertNotIn(str(self.visible.pk), found)
                self.assertNotIn(str(self.hidden_by_owner.pk), found)
                self.assertIn(str(self.other.pk), found)
        self.assertNotIn(str(self.visible.pk), self.ids(f'{LISTINGS}?search=unique'))

        # Detail view and reviews: 404 for both the anonymous user and the tenant.
        for client in (self.anon, client_for(self.tenant)):
            self.assertEqual(client.get(f'{LISTINGS}{self.visible.pk}/').status_code, 404)
            self.assertEqual(client.get(f'{LISTINGS}{self.visible.pk}/reviews/').status_code, 404)
        self.assertEqual(ListingView.objects.count(), view_before)  # the view of a hidden listing was not recorded

        # A new booking is rejected with the same response as for a hidden listing.
        response = client_for(self.tenant).post(
            BOOKINGS, {'listing': str(self.visible.pk), 'start_date': future_day(30), 'end_date': future_day(32)},
            format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'listing': ['Listing not found or not available for booking.']})

        # The data is untouched: Listing.is_active was not changed, the history is preserved.
        self.visible.refresh_from_db()
        self.assertTrue(self.visible.is_active)
        self.assertTrue(Booking.objects.filter(pk=booking.pk, status=BookingStatus.CONFIRMED).exists())
        self.assertEqual(Booking.objects.filter(listing=self.visible).count(), bookings_before)

    def test_visibility_is_restored_after_reactivation(self):
        deactivate_user(self.landlord)
        activate_user(self.landlord)
        found = self.ids(LISTINGS)
        self.assertIn(str(self.visible.pk), found)                  # was active -> visible again
        self.assertNotIn(str(self.hidden_by_owner.pk), found)       # hidden by the owner -> stays hidden
        self.assertEqual(self.anon.get(f'{LISTINGS}{self.visible.pk}/').status_code, 200)
        self.assertEqual(self.anon.get(f'{LISTINGS}{self.visible.pk}/reviews/').status_code, 200)
        response = client_for(self.tenant).post(
            BOOKINGS, {'listing': str(self.visible.pk), 'start_date': future_day(30), 'end_date': future_day(32)},
            format='json')
        self.assertEqual(response.status_code, 201)

    def test_my_listings_still_shows_own_listings_after_reactivation(self):
        deactivate_user(self.landlord)
        self.assertEqual(login('owner@example.com').status_code, 401)  # a deactivated user cannot sign in
        activate_user(self.landlord)
        response = client_for(self.landlord).get(f'{LISTINGS}my/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual({i['id'] for i in response.json()['results']},
                         {str(self.visible.pk), str(self.hidden_by_owner.pk)})


# ----------------------------------------- 2.4 user deactivation and tokens

class DeactivationTokenTests(BaseAPITestCase):
    def setUp(self):
        self.user = make_user('tok@example.com')
        self.tokens = login('tok@example.com').json()

    def test_deactivation_revokes_refresh_and_blocks_access(self):
        deactivate_user(self.user)
        self.assertEqual(login('tok@example.com').status_code, 401)
        self.assertEqual(APIClient().post(REFRESH, {'refresh': self.tokens['refresh']}, format='json').status_code, 401)
        self.assertEqual(client_for(self.user).get(ME).status_code, 401)  # the access token does not work
        self.assertEqual(
            BlacklistedToken.objects.filter(token__user=self.user).count(),
            OutstandingToken.objects.filter(user=self.user).count())

    def test_reactivation_does_not_restore_refresh_tokens(self):
        deactivate_user(self.user)
        activate_user(self.user)
        self.assertEqual(login('tok@example.com').status_code, 200)       # a new sign-in works
        self.assertEqual(APIClient().post(REFRESH, {'refresh': self.tokens['refresh']}, format='json').status_code, 401)

    def test_access_token_after_reactivation_known_limitation(self):
        # A limitation of the current JWT architecture (documented): the access token is not revoked,
        # it is only not accepted while the user is inactive. After reactivation the same
        # token is valid again until the end of its lifetime (30 minutes).
        access = self.tokens['access']
        deactivate_user(self.user)
        header = {'HTTP_AUTHORIZATION': f'Bearer {access}'}
        self.assertEqual(APIClient().get(ME, **header).status_code, 401)
        activate_user(self.user)
        self.assertEqual(APIClient().get(ME, **header).status_code, 200)


class AdminDeactivationTests(BaseAPITestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('root@example.com', PASSWORD, first_name='R', last_name='R')
        self.client.force_login(self.admin)
        self.user = make_user('victim@example.com')

    def test_is_active_is_read_only_in_change_form(self):
        response = self.client.get(f'/admin/users/user/{self.user.pk}/change/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('is_active', response.context['adminform'].readonly_fields)
        self.assertNotIn('is_active', response.context['adminform'].form.fields)

    def test_posting_is_active_in_form_does_not_change_status(self):
        # Even if the POST is forged, the form does not accept the field: deactivate_user cannot be bypassed.
        self.client.post(f'/admin/users/user/{self.user.pk}/change/', {
            'email': self.user.email, 'first_name': 'Test', 'last_name': 'User', 'phone': '',
            'is_active': '', 'date_joined_0': '2026-01-01', 'date_joined_1': '10:00:00',
            'last_login': '',
        })
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)

    def test_admin_actions_deactivate_and_activate(self):
        tokens = login('victim@example.com').json()
        data = {'action': 'deactivate_users', '_selected_action': [str(self.user.pk)]}
        self.client.post('/admin/users/user/', data)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)
        self.assertEqual(APIClient().post(REFRESH, {'refresh': tokens['refresh']}, format='json').status_code, 401)
        self.client.post('/admin/users/user/', {**data, 'action': 'activate_users'})
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.assertEqual(APIClient().post(REFRESH, {'refresh': tokens['refresh']}, format='json').status_code, 401)


# --------------------------------------------------------- 2.5 email normalization

class EmailNormalizationTests(BaseAPITestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('root@example.com', PASSWORD, first_name='R', last_name='R')
        self.client.force_login(self.admin)

    def test_manager_lowercases_whole_email(self):
        self.assertEqual(User.objects.create_user('Bob@Example.COM', PASSWORD).email, 'bob@example.com')

    def test_model_save_lowercases_email(self):
        user = make_user('save@example.com')
        user.email = 'Save.Changed@Example.com'
        user.save()
        user.refresh_from_db()
        self.assertEqual(user.email, 'save.changed@example.com')

    def test_api_register_lowercases_email(self):
        response = APIClient().post(f'{API}auth/register/', {
            'first_name': 'A', 'last_name': 'B', 'email': 'MiXed@Example.com',
            'password': PASSWORD, 're_password': PASSWORD}, format='json')
        self.assertEqual((response.status_code, response.json()['email']), (201, 'mixed@example.com'))

    def test_admin_add_lowercases_email(self):
        response = self.client.post('/admin/users/user/add/', {
            'email': 'Admin.Added@Example.com', 'first_name': 'N', 'last_name': 'U', 'phone': '',
            'groups': [Group.objects.get(name='tenant').pk], 'password1': PASSWORD, 'password2': PASSWORD})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(email='admin.added@example.com').exists())

    def test_admin_edit_lowercases_email(self):
        user = make_user('edit@example.com')
        response = self.client.post(f'/admin/users/user/{user.pk}/change/', {
            'email': 'EDIT.New@Example.com', 'first_name': 'Test', 'last_name': 'User', 'phone': '',
            'date_joined_0': '2026-01-01', 'date_joined_1': '10:00:00', 'last_login': ''})
        self.assertEqual(response.status_code, 302, getattr(response, 'context', None) and
                         response.context['adminform'].form.errors)
        user.refresh_from_db()
        self.assertEqual(user.email, 'edit.new@example.com')

    def test_admin_rejects_case_variant_of_existing_email(self):
        make_user('taken@example.com')
        response = self.client.post('/admin/users/user/add/', {
            'email': 'TAKEN@example.com', 'first_name': 'N', 'last_name': 'U', 'phone': '',
            'groups': [Group.objects.get(name='tenant').pk], 'password1': PASSWORD, 'password2': PASSWORD})
        self.assertEqual(response.status_code, 200)  # the form came back with an error, not 500/302
        self.assertEqual(User.objects.filter(email__iexact='taken@example.com').count(), 1)


# ------------------------------------------------------------ 2.8 HEAD and views

class HeadDoesNotCountViewTests(BaseAPITestCase):
    def test_head_is_not_a_view_but_get_is(self):
        listing = make_listing(make_user('own@example.com', Role.LANDLORD))
        guest = client_for(make_user('viewer@example.com'))
        self.assertEqual(guest.head(f'{LISTINGS}{listing.pk}/').status_code, 200)
        self.assertEqual(ListingView.objects.count(), 0)
        self.assertEqual(guest.get(f'{LISTINGS}{listing.pk}/').status_code, 200)
        self.assertEqual(ListingView.objects.count(), 1)


# ------------------------------------------------------ 2.9 cancellation period setting

class CancellationDeadlineSettingTests(BaseAPITestCase):
    def reload_settings(self, value):
        import config.settings as settings_module
        with mock.patch.dict(os.environ, {'BOOKING_CANCELLATION_DEADLINE_DAYS': value}):
            return importlib.reload(settings_module)

    def tearDown(self):
        # Return the settings module to its original state for the other tests.
        import config.settings as settings_module
        importlib.reload(settings_module)

    def test_negative_value_is_a_clear_configuration_error(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'BOOKING_CANCELLATION_DEADLINE_DAYS must be 0 or greater'):
            self.reload_settings('-1')

    def test_zero_and_default_style_values_are_accepted(self):
        self.assertEqual(self.reload_settings('0').BOOKING_CANCELLATION_DEADLINE_DAYS, 0)
        self.assertEqual(self.reload_settings('1').BOOKING_CANCELLATION_DEADLINE_DAYS, 1)


class TimeLimitSettingsTests(BaseAPITestCase):
    def reload_settings(self, name, value):
        import config.settings as settings_module
        with mock.patch.dict(os.environ, {name: value}):
            return importlib.reload(settings_module)

    def tearDown(self):
        import config.settings as settings_module
        importlib.reload(settings_module)

    def test_values_below_one_are_configuration_errors(self):
        for name in ('BOOKING_MAX_ADVANCE_DAYS', 'REVIEW_PERIOD_DAYS'):
            with self.subTest(name=name):
                with self.assertRaisesMessage(ImproperlyConfigured, f'{name} must be 1 or greater'):
                    self.reload_settings(name, '0')

    def test_valid_values_and_defaults(self):
        self.assertEqual(self.reload_settings('BOOKING_MAX_ADVANCE_DAYS', '1').BOOKING_MAX_ADVANCE_DAYS, 1)
        self.assertEqual(self.reload_settings('REVIEW_PERIOD_DAYS', '7').REVIEW_PERIOD_DAYS, 7)
        import config.settings as settings_module
        self.assertEqual(
            (importlib.reload(settings_module).BOOKING_MAX_ADVANCE_DAYS,
             settings_module.REVIEW_PERIOD_DAYS), (365, 30))


class SqlModeTests(BaseAPITestCase):
    def test_strict_mode_is_on_and_default_modes_are_kept(self):
        if connection.vendor != 'mysql':
            self.skipTest('SQL mode exists only in MySQL')
        with connection.cursor() as cursor:
            cursor.execute('SELECT @@session.sql_mode')
            modes = set(cursor.fetchone()[0].split(','))
        self.assertTrue({'STRICT_TRANS_TABLES', 'ONLY_FULL_GROUP_BY', 'NO_ZERO_DATE'} <= modes, modes)


# ------------------------------------------------ 2.6 race on registration (MySQL)

class ConcurrentRegistrationTests(BaseAPITransactionTestCase):
    def test_two_simultaneous_registrations_give_one_user_and_one_400(self):
        payload = {'first_name': 'Race', 'last_name': 'User', 'email': 'race@example.com',
                   'password': PASSWORD, 're_password': PASSWORD}
        for round_number in range(3):
            email = f'race{round_number}@example.com'
            data = {**payload, 'email': email}
            # Both requests pass the preliminary validate_email check: the user does not exist yet.
            serializers = []
            for _ in range(2):
                serializer = RegisterSerializer(data=data)
                self.assertTrue(serializer.is_valid(), serializer.errors)
                serializers.append(serializer)
            barrier, results = threading.Barrier(2), []

            def worker(serializer):
                try:
                    barrier.wait()
                    serializer.save()
                    results.append('created')
                except Exception as exc:  # noqa: BLE001 - record the exception type for the check
                    results.append((type(exc).__name__, getattr(exc, 'detail', None)))
                finally:
                    connections.close_all()

            threads = [threading.Thread(target=worker, args=(s,)) for s in serializers]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(results.count('created'), 1, results)
            failed = [r for r in results if r != 'created']
            self.assertEqual(len(failed), 1, results)
            self.assertEqual(failed[0][0], 'ValidationError')  # not IntegrityError -> not 500
            self.assertEqual(failed[0][1], {'email': ['A user with this email already exists.']})
            self.assertEqual(User.objects.filter(email=email).count(), 1)

    def test_other_integrity_errors_are_not_masked(self):
        # If there is no duplicate email, IntegrityError is re-raised.
        from django.db import IntegrityError
        serializer = RegisterSerializer(data={
            'first_name': 'A', 'last_name': 'B', 'email': 'x@example.com',
            'password': PASSWORD, 're_password': PASSWORD})
        self.assertTrue(serializer.is_valid())
        with mock.patch('apps.users.serializers.User.objects.create_user', side_effect=IntegrityError('other')):
            with self.assertRaises(IntegrityError):
                serializer.save()


# ----------------------------------------- 2.7 race on deleting a listing (MySQL)

class ListingDeleteTests(BaseAPITestCase):
    def setUp(self):
        self.landlord = make_user('del@example.com', Role.LANDLORD)
        self.tenant = make_user('t@example.com')
        self.listing = make_listing(self.landlord)

    def delete(self):
        return client_for(self.landlord).delete(f'{LISTINGS}{self.listing.pk}/')

    def test_listing_without_bookings_is_deleted(self):
        self.assertEqual(self.delete().status_code, 204)
        self.assertFalse(Listing.objects.filter(pk=self.listing.pk).exists())

    def test_listing_with_booking_gives_409_and_keeps_history(self):
        make_booking(self.listing, self.tenant, 10, 12, BookingStatus.CANCELLED)
        response = self.delete()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'],
                         'Cannot delete a listing with bookings. Deactivate it via toggle-status instead.')
        self.assertEqual(Booking.objects.filter(listing=self.listing).count(), 1)

    def test_protected_error_on_delete_is_409_not_500(self):
        # A booking "managed to appear" between exists() and DELETE: we emulate this by fooling exists().
        make_booking(self.listing, self.tenant, 10, 12)
        with mock.patch('django.db.models.query.QuerySet.exists', return_value=False):
            response = self.delete()
        self.assertEqual(response.status_code, 409)
        self.assertTrue(Listing.objects.filter(pk=self.listing.pk).exists())

    def test_booking_on_listing_deleted_before_lock_is_400_not_500(self):
        from apps.bookings import services
        listing_id = self.listing.pk
        self.listing.delete()
        stale = mock.Mock(pk=listing_id)  # the serializer managed to find the listing before the deletion
        with self.assertRaises(Exception) as ctx:
            services.create_booking(self.tenant, {'listing': stale, 'start_date': future_day(30), 'end_date': future_day(32)})
        self.assertEqual(ctx.exception.detail, {'listing': ['Listing not found or not available for booking.']})


class ConcurrentListingDeleteTests(BaseAPITransactionTestCase):
    def test_delete_and_booking_race_never_loses_data_or_gives_500(self):
        for round_number in range(5):
            landlord = make_user(f'l{round_number}@example.com', Role.LANDLORD)
            tenant = make_user(f't{round_number}@example.com')
            listing = make_listing(landlord)
            barrier, codes = threading.Barrier(2), {}
            payload = {'listing': str(listing.pk), 'start_date': future_day(40), 'end_date': future_day(42)}

            def deleter():
                try:
                    barrier.wait()
                    codes['delete'] = client_for(landlord).delete(f'{LISTINGS}{listing.pk}/').status_code
                finally:
                    connections.close_all()

            def booker():
                try:
                    barrier.wait()
                    codes['book'] = client_for(tenant).post(BOOKINGS, payload, format='json').status_code
                finally:
                    connections.close_all()

            threads = [threading.Thread(target=deleter), threading.Thread(target=booker)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertNotIn(500, codes.values(), f'round {round_number}: {codes}')
            exists = Listing.objects.filter(pk=listing.pk).exists()
            bookings = Booking.objects.filter(tenant=tenant).count()
            # Either the listing was deleted without a booking (the booking got 400), or the booking was created and the deletion gave 409.
            if exists:
                self.assertEqual((codes['delete'], codes['book'], bookings), (409, 201, 1), codes)
            else:
                self.assertEqual((codes['delete'], codes['book'], bookings), (204, 400, 0), codes)
            # There are no orphaned bookings.
            self.assertFalse(Booking.objects.exclude(listing__in=Listing.objects.all()).exists())


class MaxPriceModelTests(BaseAPITestCase):
    def test_price_per_night_field_allows_documented_maximum(self):
        # The price model was not changed: 10 digits, maximum 99 999 999.99.
        listing = make_listing(make_user('max@example.com', Role.LANDLORD), price=Decimal('99999999.99'))
        listing.refresh_from_db()
        self.assertEqual(listing.price, Decimal('99999999.99'))

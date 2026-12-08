import threading
from datetime import timedelta
from decimal import Decimal

from django.db import connections
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.bookings.choices.statuses import BookingStatus
from apps.bookings.models import Booking
from apps.core.tests import (
    API,
    BaseAPITestCase,
    BaseAPITransactionTestCase,
    client_for,
    make_booking,
    make_listing,
    make_user,
)
from apps.users.choices.roles import Role
from apps.users.services import deactivate_user

BOOKINGS = f'{API}bookings/'


def day(offset):
    return (timezone.localdate() + timedelta(days=offset)).isoformat()


def url(booking, action=''):
    return f'{BOOKINGS}{booking.pk}/{action}'


class BookingTestBase(BaseAPITestCase):
    def setUp(self):
        self.landlord = make_user('landlord@example.com', Role.LANDLORD)
        self.other_landlord = make_user('landlord2@example.com', Role.LANDLORD)
        self.tenant = make_user('tenant@example.com')
        self.tenant2 = make_user('tenant2@example.com')
        self.listing = make_listing(self.landlord, price=Decimal('100.00'))

    def create(self, start, end, user=None, listing=None):
        return client_for(user or self.tenant).post(
            BOOKINGS, {'listing': str((listing or self.listing).pk), 'start_date': day(start), 'end_date': day(end)},
            format='json')


class BookingAdvanceLimitTests(BookingTestBase):
    def test_check_in_beyond_the_limit_is_400(self):
        response = self.create(366, 368)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['start_date'], ['Check-in date cannot be more than 365 days ahead.'])

    def test_check_in_exactly_at_the_limit_is_201(self):
        self.assertEqual(self.create(365, 367).status_code, 201)

    @override_settings(BOOKING_MAX_ADVANCE_DAYS=30)
    def test_limit_is_configurable(self):
        self.assertEqual(self.create(31, 33).status_code, 400)
        self.assertEqual(self.create(30, 32).status_code, 201)

    def test_limit_does_not_apply_to_existing_bookings(self):
        booking = make_booking(self.listing, self.tenant, 400, 402, BookingStatus.CONFIRMED)  # created without clean()
        booking.full_clean()  # no error: the limit is a rule of creation only


class BookingModelTests(BookingTestBase):
    def test_properties(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        self.assertEqual(booking.nights, 3)
        self.assertEqual(booking.cancellation_deadline, timezone.localdate() + timedelta(days=9))
        self.assertFalse(booking.is_completed)

    @override_settings(BOOKING_CANCELLATION_DEADLINE_DAYS=3)
    def test_deadline_comes_from_settings(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        self.assertEqual(booking.cancellation_deadline, timezone.localdate() + timedelta(days=7))

    def test_overlapping_queryset(self):
        existing = make_booking(self.listing, self.tenant, 10, 15)
        today = timezone.localdate()

        def overlaps(s, e):
            return Booking.objects.overlapping(today + timedelta(days=s), today + timedelta(days=e)).exists()

        self.assertTrue(overlaps(12, 14))   # inside
        self.assertTrue(overlaps(8, 11))    # overlaps on the left
        self.assertTrue(overlaps(14, 20))   # overlaps on the right
        self.assertTrue(overlaps(5, 30))    # covers entirely
        self.assertTrue(overlaps(10, 15))   # identical
        self.assertFalse(overlaps(5, 10))   # check-out on the existing check-in day: NOT an overlap
        self.assertFalse(overlaps(15, 20))  # check-in on the existing check-out day: NOT an overlap
        self.assertFalse(overlaps(1, 5))
        self.assertTrue(existing.pk)

    def test_active_and_completed_querysets(self):
        make_booking(self.listing, self.tenant, 5, 8, BookingStatus.PENDING)
        make_booking(self.listing, self.tenant, 10, 12, BookingStatus.CONFIRMED)
        make_booking(self.listing, self.tenant, 20, 22, BookingStatus.CANCELLED)
        make_booking(self.listing, self.tenant, -10, -7, BookingStatus.CONFIRMED)
        make_booking(self.listing, self.tenant, -20, -17, BookingStatus.PENDING)
        self.assertEqual(Booking.objects.active().count(), 2)
        self.assertEqual(Booking.objects.completed().count(), 1)
        # Check-out today: the booking is already completed, not active.
        ends_today = make_booking(self.listing, self.tenant, -3, 0, BookingStatus.CONFIRMED)
        self.assertTrue(ends_today.is_completed)
        self.assertIn(ends_today, Booking.objects.completed())
        self.assertNotIn(ends_today, Booking.objects.active())

    def test_database_rejects_end_before_start(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            Booking.objects.create(listing=self.listing, tenant=self.tenant, start_date=timezone.localdate(),
                                   end_date=timezone.localdate(), price_per_night=1)


class BookingCreateTests(BookingTestBase):
    def test_tenant_creates_booking_with_fixed_price(self):
        response = self.create(10, 13)
        self.assertEqual(response.status_code, 201)
        body = response.json()
        # The DB stores the price per night, and total_price is computed: 100.00 x 3 nights.
        self.assertEqual((body['nights'], body['price_per_night'], body['total_price'], body['status']),
                         (3, '100.00', '300.00', 'pending'))
        self.assertEqual(body['cancellation_deadline'], day(9))
        self.assertEqual(body['tenant']['id'], str(self.tenant.pk))
        self.assertNotIn('email', body['tenant'])
        self.assertEqual(body['listing']['id'], str(self.listing.pk))

    def test_max_price_and_max_nights_do_not_overflow_total_price(self):
        # 99 999 999.99 x 365 ночей = 36 499 999 996.35: 13 цифр, раньше max_digits=12 давал 500.
        listing = make_listing(self.landlord, price=Decimal('99999999.99'))
        response = self.create(1, 366, listing=listing)
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual((body['nights'], body['total_price']), (365, '36499999996.35'))
        fetched = client_for(self.tenant).get(f'{BOOKINGS}{body["id"]}/')
        self.assertEqual((fetched.status_code, fetched.json()['total_price']), (200, '36499999996.35'))

    def test_total_price_is_not_taken_from_body_and_is_frozen(self):
        body = client_for(self.tenant).post(
            BOOKINGS, {'listing': str(self.listing.pk), 'start_date': day(10), 'end_date': day(12),
                       'total_price': '1.00', 'status': 'confirmed', 'tenant': str(self.tenant2.pk)},
            format='json').json()
        self.assertEqual((body['total_price'], body['status'], body['tenant']['id']), ('200.00', 'pending', str(self.tenant.pk)))
        # The listing price went up: the agreed booking total does not change.
        self.listing.price = Decimal('999.00')
        self.listing.save()
        self.assertEqual(client_for(self.tenant).get(f"{BOOKINGS}{body['id']}/").json()['total_price'], '200.00')

    def test_price_with_decimals(self):
        listing = make_listing(self.landlord, price=Decimal('33.33'))
        self.assertEqual(self.create(10, 13, listing=listing).json()['total_price'], '99.99')

    def test_date_validation(self):
        cases = {'start in the past': (-2, 3), 'end equals start': (20, 20), 'end before start': (20, 18),
                 '366 nights': (30, 30 + 366), 'whole range in the past': (-10, -5)}
        for label, (start, end) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.create(start, end).status_code, 400)

    def test_boundaries_are_accepted(self):
        self.assertEqual(self.create(0, 1).status_code, 201)           # check-in today
        self.assertEqual(self.create(100, 100 + 365).status_code, 201)  # exactly 365 nights

    def test_bad_input(self):
        client = client_for(self.tenant)
        self.assertEqual(client.post(BOOKINGS, {'listing': str(self.listing.pk), 'start_date': 'tomorrow', 'end_date': day(5)}, format='json').status_code, 400)
        self.assertEqual(client.post(BOOKINGS, {}, format='json').status_code, 400)
        self.assertEqual(client.post(BOOKINGS, {'listing': 'not-a-uuid', 'start_date': day(1), 'end_date': day(2)}, format='json').status_code, 400)
        unknown = '019a0000-0000-7000-8000-000000000000'
        self.assertEqual(client.post(BOOKINGS, {'listing': unknown, 'start_date': day(1), 'end_date': day(2)}, format='json').status_code, 400)

    def test_cannot_book_inactive_listing(self):
        hidden = make_listing(self.landlord, is_active=False)
        self.assertEqual(self.create(10, 12, listing=hidden).status_code, 400)

    def test_cannot_book_own_listing(self):
        # Without the tenant role the owner would get 403; to test the rule itself, we add the tenant group to them.
        self.landlord.add_roles(Role.TENANT)
        response = self.create(10, 12, user=self.landlord)
        self.assertEqual(response.status_code, 400)
        self.assertIn('listing', response.json())

    def test_only_tenants_can_create(self):
        self.assertEqual(self.create(10, 12, user=self.other_landlord).status_code, 403)
        self.assertEqual(APIClient().post(BOOKINGS, {}, format='json').status_code, 401)


class BookingOverlapTests(BookingTestBase):
    def test_overlap_with_confirmed_booking_is_409(self):
        make_booking(self.listing, self.tenant2, 10, 15, BookingStatus.CONFIRMED)
        for start, end in ((12, 14), (8, 11), (14, 20), (5, 30), (10, 15)):
            with self.subTest(start=start, end=end):
                self.assertEqual(self.create(start, end).status_code, 409)

    def test_adjacent_dates_with_confirmed_are_allowed(self):
        make_booking(self.listing, self.tenant2, 10, 15, BookingStatus.CONFIRMED)
        self.assertEqual(self.create(15, 17).status_code, 201)  # check-in on the check-out day
        self.assertEqual(self.create(5, 10).status_code, 201)   # check-out on the check-in day

    def test_own_overlapping_pending_is_409(self):
        make_booking(self.listing, self.tenant, 10, 15)
        self.assertEqual(self.create(12, 18).status_code, 409)
        self.assertEqual(self.create(10, 15).status_code, 409)

    def test_own_adjacent_pending_is_ok(self):
        make_booking(self.listing, self.tenant, 10, 13)
        self.assertEqual(self.create(13, 15).status_code, 201)

    def test_another_tenants_pending_does_not_block(self):
        make_booking(self.listing, self.tenant2, 10, 15)
        self.assertEqual(self.create(12, 14).status_code, 201)

    def test_cancelled_and_rejected_do_not_block(self):
        make_booking(self.listing, self.tenant2, 10, 15, BookingStatus.CANCELLED)
        make_booking(self.listing, self.tenant2, 10, 15, BookingStatus.REJECTED)
        make_booking(self.listing, self.tenant, 10, 15, BookingStatus.CANCELLED)
        self.assertEqual(self.create(11, 13).status_code, 201)

    def test_confirmed_on_another_listing_does_not_block(self):
        other = make_listing(self.landlord)
        make_booking(other, self.tenant2, 10, 15, BookingStatus.CONFIRMED)
        self.assertEqual(self.create(11, 13).status_code, 201)

    def test_conflict_error_message(self):
        make_booking(self.listing, self.tenant2, 10, 15, BookingStatus.CONFIRMED)
        self.assertIn('already booked', self.create(11, 13).json()['detail'])


class BookingConfirmRejectTests(BookingTestBase):
    def confirm(self, booking, user=None):
        return client_for(user or self.landlord).patch(url(booking, 'confirm/'))

    def reject(self, booking, user=None):
        return client_for(user or self.landlord).patch(url(booking, 'reject/'))

    def status_of(self, booking):
        booking.refresh_from_db()
        return booking.status

    def test_owner_confirms_pending(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        response = self.confirm(booking)
        self.assertEqual((response.status_code, response.json()['status']), (200, 'confirmed'))

    def test_landlord_can_reject_expired_pending(self):
        expired = make_booking(self.listing, self.tenant, -2, 2)
        self.assertTrue(expired.is_expired)
        response = self.reject(expired)
        self.assertEqual((response.status_code, response.json()['status']), (200, 'rejected'))

    def test_cannot_confirm_expired_pending(self):
        expired = make_booking(self.listing, self.tenant, -2, 2)
        response = self.confirm(expired)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'], 'Booking request has expired.')
        self.assertEqual(self.status_of(expired), 'pending')

    def test_confirm_auto_rejects_overlapping_pending_only(self):
        main = make_booking(self.listing, self.tenant, 10, 15)
        overlapping = make_booking(self.listing, self.tenant2, 12, 18)
        adjacent = make_booking(self.listing, self.tenant2, 15, 17)      # adjacent: no overlap
        far = make_booking(self.listing, self.tenant2, 40, 45)
        other_listing = make_booking(make_listing(self.landlord), self.tenant2, 11, 14)
        cancelled = make_booking(self.listing, self.tenant2, 11, 13, BookingStatus.CANCELLED)
        self.assertEqual(self.confirm(main).status_code, 200)
        self.assertEqual(self.status_of(overlapping), 'rejected')
        self.assertEqual(self.status_of(adjacent), 'pending')
        self.assertEqual(self.status_of(far), 'pending')
        self.assertEqual(self.status_of(other_listing), 'pending')       # another listing is not affected
        self.assertEqual(self.status_of(cancelled), 'cancelled')         # cancelled ones are left alone

    def test_auto_reject_updates_updated_at(self):
        main = make_booking(self.listing, self.tenant, 10, 15)
        victim = make_booking(self.listing, self.tenant2, 12, 18)
        before = victim.updated_at
        self.confirm(main)
        victim.refresh_from_db()
        self.assertGreater(victim.updated_at, before)  # update() does not fire auto_now: set manually

    def test_confirm_conflicting_with_confirmed_is_409_and_changes_nothing(self):
        make_booking(self.listing, self.tenant2, 10, 15, BookingStatus.CONFIRMED)
        # Such a pair could only appear in a race: we test the protection of confirm itself.
        ghost = make_booking(self.listing, self.tenant, 12, 14)
        sibling = make_booking(self.listing, self.tenant2, 20, 22)
        response = self.confirm(ghost)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.status_of(ghost), 'pending')    # the transaction was rolled back
        self.assertEqual(self.status_of(sibling), 'pending')

    def test_confirm_only_pending(self):
        for status_ in (BookingStatus.CONFIRMED, BookingStatus.REJECTED, BookingStatus.CANCELLED):
            with self.subTest(status=status_):
                booking = make_booking(self.listing, self.tenant, 10, 13, status_)
                self.assertEqual(self.confirm(booking).status_code, 409)
                booking.delete()

    def test_cannot_confirm_booking_that_already_started(self):
        booking = make_booking(self.listing, self.tenant, -2, 3)
        self.assertEqual(self.confirm(booking).status_code, 409)

    def test_confirm_permissions(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        self.assertEqual(self.confirm(booking, self.tenant).status_code, 403)             # tenant
        self.assertEqual(self.confirm(booking, self.other_landlord).status_code, 404)     # another landlord
        self.assertEqual(APIClient().patch(url(booking, 'confirm/')).status_code, 401)
        self.assertEqual(self.status_of(booking), 'pending')

    def test_reject_pending(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        response = self.reject(booking)
        self.assertEqual((response.status_code, response.json()['status']), (200, 'rejected'))
        self.assertEqual(self.reject(booking).status_code, 409)   # not allowed a second time

    def test_reject_only_pending(self):
        for status_ in (BookingStatus.CONFIRMED, BookingStatus.CANCELLED):
            with self.subTest(status=status_):
                booking = make_booking(self.listing, self.tenant, 10, 13, status_)
                self.assertEqual(self.reject(booking).status_code, 409)
                booking.delete()

    def test_reject_permissions(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        self.assertEqual(self.reject(booking, self.tenant).status_code, 403)
        self.assertEqual(self.reject(booking, self.other_landlord).status_code, 404)
        self.assertEqual(APIClient().patch(url(booking, 'reject/')).status_code, 401)

    def test_rejected_dates_become_free(self):
        booking = make_booking(self.listing, self.tenant2, 10, 13)
        self.reject(booking)
        self.assertEqual(self.create(10, 13).status_code, 201)

    def test_confirmed_booking_blocks_new_requests_for_its_dates(self):
        booking = make_booking(self.listing, self.tenant2, 10, 13)
        self.confirm(booking)
        self.assertEqual(self.create(11, 12).status_code, 409)

    def test_confirmed_booking_can_be_followed_by_adjacent_one(self):
        first = make_booking(self.listing, self.tenant, 10, 13)
        second = make_booking(self.listing, self.tenant2, 13, 16)
        self.assertEqual(self.confirm(first).status_code, 200)
        self.assertEqual(self.confirm(second).status_code, 200)  # adjacent dates are no conflict


class BookingCancelTests(BookingTestBase):
    def cancel(self, booking, user=None):
        return client_for(user or self.tenant).patch(url(booking, 'cancel/'))

    def test_cancel_pending_and_confirmed(self):
        for status_ in (BookingStatus.PENDING, BookingStatus.CONFIRMED):
            with self.subTest(status=status_):
                booking = make_booking(self.listing, self.tenant, 10, 13, status_)
                response = self.cancel(booking)
                self.assertEqual((response.status_code, response.json()['status']), (200, 'cancelled'))
                booking.delete()

    @override_settings(BOOKING_CANCELLATION_DEADLINE_DAYS=1)
    def test_deadline_boundary(self):
        # Срок отмены действует только для подтверждённой брони.
        # Check-in tomorrow, deadline "today": the last allowed day, cancelling is still possible.
        self.assertEqual(
            self.cancel(make_booking(self.listing, self.tenant, 1, 3, BookingStatus.CONFIRMED)).status_code, 200)
        # Check-in today, deadline yesterday: too late.
        late = make_booking(self.listing, self.tenant, 0, 2, BookingStatus.CONFIRMED)
        response = self.cancel(late)
        self.assertEqual(response.status_code, 409)
        self.assertIn('deadline', response.json()['detail'])
        late.refresh_from_db()
        self.assertEqual(late.status, 'confirmed')

    @override_settings(BOOKING_CANCELLATION_DEADLINE_DAYS=5)
    def test_deadline_is_configurable(self):
        confirmed = BookingStatus.CONFIRMED
        self.assertEqual(self.cancel(make_booking(self.listing, self.tenant, 5, 8, confirmed)).status_code, 200)
        self.assertEqual(self.cancel(make_booking(self.listing, self.tenant, 4, 8, confirmed)).status_code, 409)

    @override_settings(BOOKING_CANCELLATION_DEADLINE_DAYS=5)
    def test_pending_ignores_cancellation_deadline(self):
        # Pending-заявку можно отозвать, даже когда срок отмены для confirmed уже прошёл.
        pending = make_booking(self.listing, self.tenant, 2, 5)
        self.assertEqual(self.cancel(pending).status_code, 200)

    def test_tenant_can_withdraw_expired_pending(self):
        # Заезд уже наступил, ответа не было: заявка просрочена, но арендатор вправе её отозвать.
        expired = make_booking(self.listing, self.tenant, -2, 2)
        self.assertTrue(expired.is_expired)
        response = self.cancel(expired)
        self.assertEqual((response.status_code, response.json()['status']), (200, 'cancelled'))

    def test_cannot_cancel_finished_or_ongoing(self):
        self.assertEqual(self.cancel(make_booking(self.listing, self.tenant, -10, -7, BookingStatus.CONFIRMED)).status_code, 409)
        self.assertEqual(self.cancel(make_booking(self.listing, self.tenant, -1, 3, BookingStatus.CONFIRMED)).status_code, 409)

    def test_cannot_cancel_in_wrong_status(self):
        for status_ in (BookingStatus.CANCELLED, BookingStatus.REJECTED):
            with self.subTest(status=status_):
                booking = make_booking(self.listing, self.tenant, 10, 13, status_)
                self.assertEqual(self.cancel(booking).status_code, 409)
                booking.delete()

    def test_cancel_permissions(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        self.assertEqual(self.cancel(booking, self.tenant2).status_code, 404)        # someone else's booking
        self.assertEqual(self.cancel(booking, self.other_landlord).status_code, 404)  # another landlord
        self.assertEqual(APIClient().patch(url(booking, 'cancel/')).status_code, 401)

    def test_cancelled_by_is_saved_for_tenant(self):
        response = self.cancel(make_booking(self.listing, self.tenant, 10, 13))
        self.assertEqual(response.json()['cancelled_by'], 'tenant')

    def test_owner_cancels_confirmed_before_check_in(self):
        booking = make_booking(self.listing, self.tenant, 10, 13, BookingStatus.CONFIRMED)
        response = self.cancel(booking, self.landlord)
        self.assertEqual((response.status_code, response.json()['status']), (200, 'cancelled'))
        self.assertEqual(response.json()['cancelled_by'], 'landlord')
        booking.refresh_from_db()
        self.assertEqual(booking.cancelled_by, 'landlord')

    def test_owner_cancel_ignores_tenant_deadline(self):
        # The tenant's deadline does not apply to the owner: only "before the check-in day" does.
        booking = make_booking(self.listing, self.tenant, 1, 3, BookingStatus.CONFIRMED)
        with override_settings(BOOKING_CANCELLATION_DEADLINE_DAYS=5):
            self.assertEqual(self.cancel(booking, self.landlord).status_code, 200)

    def test_owner_cannot_cancel_pending(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        response = self.cancel(booking, self.landlord)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'], 'Use reject for pending requests.')
        booking.refresh_from_db()
        self.assertEqual((booking.status, booking.cancelled_by), ('pending', None))

    def test_owner_cannot_cancel_after_check_in(self):
        for start, end in ((0, 3), (-2, 3), (-10, -7)):  # check-in today, ongoing, finished
            with self.subTest(start=start):
                booking = make_booking(self.listing, self.tenant, start, end, BookingStatus.CONFIRMED)
                self.assertEqual(self.cancel(booking, self.landlord).status_code, 409)
                booking.delete()

    def test_owner_cannot_cancel_rejected_or_cancelled(self):
        for status_ in (BookingStatus.CANCELLED, BookingStatus.REJECTED):
            with self.subTest(status=status_):
                booking = make_booking(self.listing, self.tenant, 10, 13, status_)
                self.assertEqual(self.cancel(booking, self.landlord).status_code, 409)
                booking.delete()

    def test_cancel_frees_dates_for_others(self):
        confirmed = make_booking(self.listing, self.tenant, 10, 13, BookingStatus.CONFIRMED)
        self.assertEqual(self.create(11, 12, user=self.tenant2).status_code, 409)
        self.cancel(confirmed)
        self.assertEqual(self.create(11, 12, user=self.tenant2).status_code, 201)


class BookingReadTests(BookingTestBase):
    def test_detail_visible_to_tenant_and_listing_owner_only(self):
        booking = make_booking(self.listing, self.tenant, 10, 13)
        self.assertEqual(client_for(self.tenant).get(url(booking)).status_code, 200)
        self.assertEqual(client_for(self.landlord).get(url(booking)).status_code, 200)
        self.assertEqual(client_for(self.tenant2).get(url(booking)).status_code, 404)
        self.assertEqual(client_for(self.other_landlord).get(url(booking)).status_code, 404)
        self.assertEqual(APIClient().get(url(booking)).status_code, 401)

    def test_list_contains_only_own_bookings(self):
        mine = make_booking(self.listing, self.tenant, 10, 13)
        make_booking(self.listing, self.tenant2, 20, 23)
        results = client_for(self.tenant).get(BOOKINGS).json()['results']
        self.assertEqual([x['id'] for x in results], [str(mine.pk)])

    def test_state_filters(self):
        pending = make_booking(self.listing, self.tenant, 10, 12, BookingStatus.PENDING)
        confirmed = make_booking(self.listing, self.tenant, 20, 22, BookingStatus.CONFIRMED)
        cancelled = make_booking(self.listing, self.tenant, 30, 32, BookingStatus.CANCELLED)
        rejected = make_booking(self.listing, self.tenant, 40, 42, BookingStatus.REJECTED)
        finished = make_booking(self.listing, self.tenant, -10, -7, BookingStatus.CONFIRMED)
        client = client_for(self.tenant)

        def ids(state):
            return {x['id'] for x in client.get(f'{BOOKINGS}?state={state}').json()['results']}

        self.assertEqual(ids('active'), {str(pending.pk), str(confirmed.pk)})
        self.assertEqual(ids('completed'), {str(finished.pk)})
        self.assertEqual(ids('cancelled'), {str(cancelled.pk)})
        self.assertEqual(ids('rejected'), {str(rejected.pk)})
        self.assertEqual(len(client.get(BOOKINGS).json()['results']), 5)  # no filter: all

    def test_invalid_state_is_400(self):
        self.assertEqual(client_for(self.tenant).get(f'{BOOKINGS}?state=bogus').status_code, 400)

    def test_is_completed_flag_in_response(self):
        finished = make_booking(self.listing, self.tenant, -10, -7, BookingStatus.CONFIRMED)
        self.assertTrue(client_for(self.tenant).get(url(finished)).json()['is_completed'])

    def test_list_permissions(self):
        self.assertEqual(client_for(self.landlord).get(BOOKINGS).status_code, 403)
        self.assertEqual(APIClient().get(BOOKINGS).status_code, 401)

    def test_landlord_requests_only_for_own_listings(self):
        mine = make_booking(self.listing, self.tenant, 10, 13)
        make_booking(make_listing(self.other_landlord), self.tenant, 10, 13)
        results = client_for(self.landlord).get(f'{BOOKINGS}requests/').json()['results']
        self.assertEqual([x['id'] for x in results], [str(mine.pk)])
        self.assertEqual(client_for(self.other_landlord).get(f'{BOOKINGS}requests/').json()['count'], 1)

    def test_requests_status_filter(self):
        make_booking(self.listing, self.tenant, 10, 12, BookingStatus.PENDING)
        make_booking(self.listing, self.tenant, 20, 22, BookingStatus.CONFIRMED)
        client = client_for(self.landlord)
        self.assertEqual(client.get(f'{BOOKINGS}requests/?status=pending').json()['count'], 1)
        self.assertEqual(client.get(f'{BOOKINGS}requests/?status=confirmed').json()['count'], 1)
        self.assertEqual(client.get(f'{BOOKINGS}requests/?status=rejected').json()['count'], 0)
        self.assertEqual(client.get(f'{BOOKINGS}requests/?status=bogus').status_code, 400)

    def test_requests_permissions(self):
        self.assertEqual(client_for(self.tenant).get(f'{BOOKINGS}requests/').status_code, 403)
        self.assertEqual(APIClient().get(f'{BOOKINGS}requests/').status_code, 401)


class ConcurrentConfirmTests(BaseAPITransactionTestCase):
    """Race: the owner (double click, two devices) confirms TWO overlapping requests at the same time.

    APITransactionTestCase is needed: a plain TestCase wraps the test in a single transaction,
    and the threads would not see each other's data. Here the transactions are real, as in production.
    """

    def test_two_simultaneous_confirms_never_double_book(self):
        landlord = make_user('landlord@example.com', Role.LANDLORD)
        tenant_a, tenant_b = make_user('a@example.com'), make_user('b@example.com')

        for round_number in range(5):
            listing = make_listing(landlord, title=f'Race listing {round_number}')
            first = make_booking(listing, tenant_a, 40, 45)
            second = make_booking(listing, tenant_b, 43, 48)
            barrier, statuses = threading.Barrier(2), []

            def worker(booking):
                try:
                    barrier.wait()  # both requests start at the same time
                    statuses.append(client_for(landlord).patch(url(booking, 'confirm/')).status_code)
                finally:
                    connections.close_all()  # we close the thread's connection ourselves

            threads = [threading.Thread(target=worker, args=(b,)) for b in (first, second)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            # Exactly one is confirmed, the other got 409; no 500 (deadlock).
            self.assertEqual(sorted(statuses), [200, 409], f'round {round_number}: {statuses}')
            self.assertEqual(Booking.objects.filter(listing=listing, status=BookingStatus.CONFIRMED).count(), 1)
            self.assertEqual(Booking.objects.filter(listing=listing, status=BookingStatus.REJECTED).count(), 1)


class HiddenListingRequestsTests(BookingTestBase):
    def status_of(self, booking):
        booking.refresh_from_db()
        return booking.status

    def toggle(self, is_active):
        return client_for(self.landlord).patch(
            f'{API}listings/{self.listing.pk}/toggle-status/', {'is_active': is_active}, format='json')

    def test_hiding_rejects_pending_and_keeps_confirmed(self):
        pending = make_booking(self.listing, self.tenant, 10, 13)
        confirmed = make_booking(self.listing, self.tenant2, 20, 23, BookingStatus.CONFIRMED)
        other = make_booking(make_listing(self.landlord, title='Other'), self.tenant, 10, 13)
        self.assertEqual(self.toggle(False).status_code, 200)
        self.assertEqual(self.status_of(pending), 'rejected')
        self.assertEqual(self.status_of(confirmed), 'confirmed')  # an obligation to the tenant
        self.assertEqual(self.status_of(other), 'pending')        # other listings are not affected

    def test_showing_again_does_not_touch_bookings(self):
        self.toggle(False)
        self.assertEqual(self.toggle(True).status_code, 200)
        pending = make_booking(self.listing, self.tenant, 10, 13)
        self.assertEqual(self.toggle(True).status_code, 200)
        self.assertEqual(self.status_of(pending), 'pending')

    def test_confirm_on_hidden_listing_is_409(self):
        pending = make_booking(self.listing, self.tenant, 10, 13)
        # Hidden directly in the DB: this is a request that slipped past the automatic rejection.
        type(self.listing).objects.filter(pk=self.listing.pk).update(is_active=False)
        response = client_for(self.landlord).patch(url(pending, 'confirm/'))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'], 'Listing is not available for booking.')
        self.assertEqual(self.status_of(pending), 'pending')

    def test_deactivating_owner_rejects_pending_requests(self):
        second = make_listing(self.landlord, title='Second')
        pending = [make_booking(self.listing, self.tenant, 10, 13), make_booking(second, self.tenant2, 10, 13)]
        confirmed = make_booking(self.listing, self.tenant2, 20, 23, BookingStatus.CONFIRMED)
        foreign = make_booking(make_listing(self.other_landlord), self.tenant, 10, 13)
        deactivate_user(self.landlord)
        self.assertEqual([self.status_of(b) for b in pending], ['rejected', 'rejected'])
        self.assertEqual(self.status_of(confirmed), 'confirmed')
        self.assertEqual(self.status_of(foreign), 'pending')

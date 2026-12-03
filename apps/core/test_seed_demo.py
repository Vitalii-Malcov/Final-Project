"""Tests des Demo-Daten-Generators (python manage.py seed_demo).

Geprüft wird: Mengen und Vielfalt der Daten, Idempotenz, Einhaltung der Modell- und Geschäftsregeln,
Daten relativ zum heutigen Datum, Sicherheit der Showcase-Konten, sicheres Löschen nur der Demo-Daten
und dass die vorbereiteten Szenarien mit der echten API funktionieren.
"""
import io
import json
import os
import tempfile
from collections import Counter
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.bookings.choices.statuses import BookingStatus
from apps.bookings.models import Booking
from apps.core.management.commands.seed_demo import DEMO_DOMAIN, SHOWCASE, email_for
from apps.core.tests import make_user
from apps.listings.choices.housing_types import HousingType
from apps.listings.models import Listing, ListingView, SearchQuery
from apps.reviews.models import Review
from apps.users.choices.roles import Role
from apps.users.models import User

API = '/api/v1/'
MAIN_LISTING = 'Karl-Liebknecht-Straße 12'   # Adresse des Hauptinserats (Berlin, landlord01)


def run_seed(*args, **kwargs):
    out = StringIO()
    call_command('seed_demo', *args, stdout=out, **kwargs)
    return out.getvalue()


def demo_users():
    return User.objects.filter(email__endswith='@' + DEMO_DOMAIN)


def demo_counts():
    users = demo_users()
    return {
        'users': users.count(),
        'listings': Listing.objects.filter(owner__in=users).count(),
        'bookings': Booking.objects.filter(listing__owner__in=users).count(),
        'reviews': Review.objects.filter(booking__listing__owner__in=users).count(),
        'views': ListingView.objects.filter(listing__owner__in=users).count(),
        'searches': SearchQuery.objects.filter(user__in=users).count(),
    }


class SeedDemoBase(TestCase):
    """Erzeugt die Demo-Daten einmal pro Klasse (eine Transaktion, Rollback am Ende)."""

    @classmethod
    def setUpTestData(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.creds_path = os.path.join(cls.tmp.name, 'creds.json')
        cls.output = run_seed(credentials_file=cls.creds_path)
        with open(cls.creds_path, encoding='utf-8') as handle:
            cls.creds = json.load(handle)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.tmp.cleanup()

    def login(self, role):
        client = APIClient()
        response = client.post(f'{API}auth/login/', {'email': self.creds[role]['email'],
                                                     'password': self.creds[role]['password']}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {response.json()["access"]}')
        return client

    @staticmethod
    def main_listing():
        return Listing.objects.get(address=MAIN_LISTING)


class SeedDemoDataTests(SeedDemoBase):
    def test_users_by_role_and_no_admin_rights(self):
        users = demo_users()
        self.assertEqual(users.count(), 35)
        roles = Counter(tuple(user.roles) for user in users)
        self.assertEqual(roles[('landlord',)], 10)
        self.assertEqual(roles[('tenant',)], 20)
        self.assertEqual(roles[('landlord', 'tenant')], 5)
        self.assertFalse(users.filter(is_staff=True).exists() or users.filter(is_superuser=True).exists())

    def test_listings_cover_cities_types_and_states(self):
        listings = Listing.objects.filter(owner__in=demo_users())
        self.assertEqual(listings.count(), 50)
        cities = set(listings.values_list('city', flat=True))
        self.assertTrue({'Frankfurt', 'Berlin', 'Hamburg', 'München', 'Köln', 'Düsseldorf'} <= cities)
        self.assertGreaterEqual(len(cities), 10)
        self.assertEqual(set(listings.values_list('housing_type', flat=True)), set(HousingType.values))
        self.assertTrue(listings.filter(is_active=True).exists() and listings.filter(is_active=False).exists())
        self.assertGreater(len(set(listings.values_list('price', flat=True))), 30)   # viele verschiedene Preise
        self.assertGreater(len(set(listings.values_list('rooms', flat=True))), 3)

    def test_booking_volume_and_every_status(self):
        today = timezone.localdate()
        bookings = Booking.objects.filter(listing__owner__in=demo_users())
        self.assertGreaterEqual(bookings.count(), 100)
        self.assertEqual(set(bookings.values_list('status', flat=True)), set(BookingStatus.values))
        self.assertTrue(bookings.completed().exists())                                        # abgeschlossen
        self.assertTrue(bookings.filter(status='confirmed', start_date__lte=today, end_date__gt=today).exists())  # laufend
        self.assertTrue(bookings.filter(status='confirmed', start_date__gt=today).exists())   # zukünftig
        self.assertTrue(bookings.filter(status='pending', start_date__gte=today).exists())    # offene Anfrage
        self.assertTrue(bookings.filter(status='pending', start_date__lt=today).exists())     # abgelaufene Anfrage

    def test_model_rules_are_respected(self):
        for listing in Listing.objects.filter(owner__in=demo_users()):
            listing.full_clean()                       # Validatoren des Modells (Länge, Preis, Zimmer, Typ)
        for booking in Booking.objects.filter(listing__owner__in=demo_users()).select_related('listing'):
            booking.clean(check_overlap=booking.status == BookingStatus.CONFIRMED)
            self.assertNotEqual(booking.listing.owner_id, booking.tenant_id)   # nie das eigene Inserat
            self.assertGreaterEqual(booking.price_per_night, 1)
        for review in Review.objects.filter(booking__listing__owner__in=demo_users()):
            review.full_clean()
            self.assertIn(review.rating, range(1, 6))

    def test_confirmed_bookings_never_overlap(self):
        for listing in Listing.objects.filter(owner__in=demo_users()):
            confirmed = list(Booking.objects.filter(listing=listing, status='confirmed').order_by('start_date'))
            for first, second in zip(confirmed, confirmed[1:]):
                self.assertLessEqual(first.end_date, second.start_date, listing.address)

    def test_reviews_only_for_completed_stays(self):
        reviews = Review.objects.filter(booking__listing__owner__in=demo_users())
        self.assertGreater(reviews.count(), 20)
        self.assertEqual(set(reviews.values_list('rating', flat=True)), {1, 2, 3, 4, 5})
        completed = Booking.objects.completed()
        self.assertFalse(reviews.exclude(booking__in=completed).exists())
        for review in reviews.select_related('booking'):
            self.assertGreater(review.created_at.date(), review.booking.end_date - timedelta(days=1))

    def test_price_is_frozen_at_booking_time(self):
        different = [b for b in Booking.objects.filter(listing__owner__in=demo_users()).select_related('listing')
                     if b.price_per_night != b.listing.price]
        self.assertGreater(len(different), 10)   # Preis der Buchung weicht vom heutigen Inseratspreis ab

    def test_history_exists_and_popularity_counts_distinct_users(self):
        self.assertGreater(ListingView.objects.count(), 300)
        listing = self.main_listing()
        views = ListingView.objects.filter(listing=listing)
        self.assertGreater(views.count(), views.values('user').distinct().count())   # Wiederholungen vorhanden
        client = APIClient()
        top = client.get(f'{API}listings/popular/').json()['results'][0]
        self.assertEqual(top['id'], str(listing.pk))
        self.assertEqual(top['views_count'], views.values('user').distinct().count())
        popular = client.get(f'{API}listings/searches/popular/?limit=5').json()
        self.assertEqual(popular[0]['keyword'], 'berlin')
        self.assertEqual([item['count'] for item in popular], sorted((i['count'] for i in popular), reverse=True))

    def test_timestamps_are_in_the_past(self):
        now = timezone.now()
        self.assertFalse(Booking.objects.filter(created_at__gt=now).exists())
        self.assertFalse(Review.objects.filter(created_at__gt=now).exists())
        self.assertFalse(ListingView.objects.filter(viewed_at__gt=now).exists())
        self.assertFalse(SearchQuery.objects.filter(created_at__gt=now).exists())
        self.assertTrue(Booking.objects.filter(created_at__lt=now - timedelta(days=30)).exists())

    def test_second_run_creates_nothing(self):
        before = demo_counts()
        output = run_seed(credentials_file=self.creds_path)
        self.assertIn('users=0, listings=0, bookings=0, reviews=0, views=0, searches=0', output)
        self.assertEqual(demo_counts(), before)
        self.assertEqual(Counter(Listing.objects.values_list('address', flat=True)).most_common(1)[0][1], 1)


class SeedDemoAccountsTests(SeedDemoBase):
    def test_only_showcase_accounts_can_log_in(self):
        self.assertEqual(set(self.creds), {'landlord', 'tenant', 'both'})
        for role in self.creds:
            self.login(role)
        self.assertEqual(demo_users().filter(password__startswith='!').count(), 32)   # unbenutzbares Passwort
        other = demo_users().exclude(email__in=[c['email'] for c in self.creds.values()]).first()
        response = APIClient().post(f'{API}auth/login/', {'email': other.email, 'password': 'anything'}, format='json')
        self.assertEqual(response.status_code, 401)

    def test_showcase_roles(self):
        by_email = {user.email: user for user in demo_users()}
        self.assertEqual(by_email[email_for('landlord01')].roles, ['landlord'])
        self.assertEqual(by_email[email_for('tenant01')].roles, ['tenant'])
        self.assertEqual(by_email[email_for('both01')].roles, ['landlord', 'tenant'])

    def test_passwords_are_never_printed_and_file_is_private(self):
        for credentials in self.creds.values():
            self.assertNotIn(credentials['password'], self.output)
            self.assertGreaterEqual(len(credentials['password']), 20)
        if os.name != 'nt':   # Dateirechte 600 gibt es nur unter Linux/macOS
            self.assertEqual(os.stat(self.creds_path).st_mode & 0o777, 0o600)

    def test_credentials_are_required_for_a_fresh_database(self):
        run_seed('--purge', '--yes')
        with self.assertRaises(CommandError):
            run_seed()
        with mock.patch('sys.stdin', io.StringIO('not json')), self.assertRaises(CommandError):
            run_seed('--credentials-stdin')

    def test_credentials_from_stdin(self):
        run_seed('--purge', '--yes')
        with mock.patch('sys.stdin', io.StringIO(json.dumps(self.creds))):
            run_seed('--credentials-stdin')
        self.login('tenant')   # das Passwort aus der Eingabe gilt


class SeedDemoScenarioTests(SeedDemoBase):
    """Die vorbereiteten Szenarien funktionieren mit der echten API (Grundlage der Demo-Anleitung)."""

    def test_tenant_review_flow_and_duplicate_conflict(self):
        tenant = self.login('tenant')
        listing = self.main_listing()
        url = f'{API}listings/{listing.pk}/reviews/'
        self.assertEqual(tenant.post(url, {'rating': 5, 'comment': 'Great flat.'}, format='json').status_code, 201)
        # Beide abgeschlossenen Aufenthalte sind jetzt bewertet: der nächste Versuch ist ein Konflikt.
        self.assertEqual(tenant.post(url, {'rating': 4, 'comment': 'Again.'}, format='json').status_code, 409)
        self.assertEqual(tenant.post(url, {'rating': 6, 'comment': 'Too high.'}, format='json').status_code, 400)

    def test_review_without_completed_stay_is_forbidden(self):
        both = self.login('both')   # hat bei diesem Inserat keinen abgeschlossenen Aufenthalt
        listing = self.main_listing()
        response = both.post(f'{API}listings/{listing.pk}/reviews/', {'rating': 5, 'comment': 'Nice.'}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_confirming_one_request_rejects_the_overlapping_ones(self):
        landlord = self.login('landlord')
        pending = Booking.objects.filter(listing=self.main_listing(), status='pending',
                                         start_date__gt=timezone.localdate() + timedelta(days=30))
        pending_ids = list(pending.values_list('pk', flat=True))
        self.assertEqual(len(pending_ids), 3)   # drei sich überschneidende offene Anfragen
        chosen = pending.get(tenant__email=email_for('tenant02'))
        self.assertEqual(landlord.patch(f'{API}bookings/{chosen.pk}/confirm/').status_code, 200)
        self.assertEqual(Counter(Booking.objects.filter(pk__in=pending_ids).values_list('status', flat=True)),
                         Counter({'confirmed': 1, 'rejected': 2}))
        other = Booking.objects.filter(pk__in=pending_ids).exclude(pk=chosen.pk).first()
        self.assertEqual(landlord.patch(f'{API}bookings/{other.pk}/confirm/').status_code, 409)   # nicht mehr offen

    def test_cancellation_after_deadline_and_before_it(self):
        tenant = self.login('tenant')
        listing = self.main_listing()
        today = timezone.localdate()
        future = Booking.objects.get(listing=listing, tenant__email=email_for('tenant01'), status='confirmed',
                                     start_date__gt=today)
        self.assertEqual(tenant.patch(f'{API}bookings/{future.pk}/cancel/').status_code, 200)
        ongoing = Booking.objects.get(listing=listing, tenant__email=email_for('tenant03'),
                                      status='confirmed', start_date__lte=today, end_date__gt=today)
        other_tenant = APIClient()   # tenant03 hat kein Passwort: Token wird direkt ausgestellt
        from rest_framework_simplejwt.tokens import AccessToken
        other_tenant.credentials(HTTP_AUTHORIZATION=f'Bearer {AccessToken.for_user(ongoing.tenant)}')
        response = other_tenant.patch(f'{API}bookings/{ongoing.pk}/cancel/')
        self.assertEqual(response.status_code, 409)
        self.assertIn('deadline', response.json()['detail'])

    def test_landlord_sees_requests_and_cannot_book_own_listing(self):
        landlord = self.login('landlord')
        requests = landlord.get(f'{API}bookings/requests/?status=pending').json()
        self.assertGreaterEqual(requests['count'], 5)
        both = self.login('both')
        own = Listing.objects.filter(owner__email=email_for('both01'), is_active=True).first()
        today = timezone.localdate()
        response = both.post(f'{API}bookings/', {'listing': str(own.pk), 'start_date': str(today + timedelta(days=3)),
                                                   'end_date': str(today + timedelta(days=5))}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_main_listing_matches_swagger_example_search(self):
        found = APIClient().get(f'{API}listings/', {'search': 'flat balcony', 'city': 'berlin'}).json()
        self.assertEqual([item['address'] for item in found['results']], [MAIN_LISTING])


class SeedDemoRelativeDatesTests(TestCase):
    def test_dates_follow_the_current_date(self):
        """Wird der Generator an einem anderen Tag ausgeführt, verschieben sich alle Daten mit."""
        later = timezone.localdate() + timedelta(days=200)
        later_now = timezone.now() + timedelta(days=200)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch('django.utils.timezone.localdate', return_value=later), \
                mock.patch('django.utils.timezone.now', return_value=later_now):
            run_seed(credentials_file=os.path.join(tmp, 'c.json'))
            bookings = Booking.objects.filter(listing__owner__in=demo_users())
            self.assertTrue(bookings.completed().exists())
            self.assertTrue(bookings.filter(status='pending', start_date__lt=later).exists())
            self.assertTrue(bookings.filter(status='confirmed', start_date__gt=later).exists())
            self.assertGreater(bookings.order_by('-end_date').first().end_date, later)
            self.assertLess(bookings.order_by('start_date').first().start_date, later - timedelta(days=100))


class SeedDemoPurgeTests(SeedDemoBase):
    def test_purge_requires_confirmation(self):
        with self.assertRaises(CommandError):
            run_seed('--purge')
        self.assertEqual(demo_counts()['users'], 35)

    def test_purge_removes_only_demo_data(self):
        admin = User.objects.create_superuser('admin@example.com', 'x', first_name='A', last_name='B')
        landlord = make_user('real.landlord@example.com', Role.LANDLORD)
        tenant = make_user('real.tenant@example.com', Role.TENANT)
        listing = Listing.objects.create(
            owner=landlord, title='Real listing', description='A real description with enough text.',
            city='Berlin', address='Real street 1', price=50, rooms=1, housing_type='room')
        today = timezone.localdate()
        booking = Booking.objects.create(listing=listing, tenant=tenant, start_date=today + timedelta(days=5),
                                         end_date=today + timedelta(days=7), price_per_night=50)
        real_search = SearchQuery.objects.create(keyword='real', user=tenant)

        output = run_seed('--purge', '--yes')
        self.assertIn('Gelöscht: users=35', output)
        self.assertEqual(demo_counts(), dict.fromkeys(demo_counts(), 0))
        for obj in (admin, landlord, tenant, listing, booking, real_search):
            self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists(), obj)
        self.assertEqual(User.objects.count(), 3)

    def test_purge_keeps_demo_listing_with_a_real_booking(self):
        tenant = make_user('real.guest@example.com', Role.TENANT)
        listing = self.main_listing()
        today = timezone.localdate()
        real_booking = Booking.objects.create(listing=listing, tenant=tenant,
                                              start_date=today + timedelta(days=200),
                                              end_date=today + timedelta(days=202), price_per_night=listing.price)
        output = run_seed('--purge', '--yes')
        self.assertIn('bleiben erhalten', output)
        self.assertTrue(Booking.objects.filter(pk=real_booking.pk).exists())
        self.assertTrue(Listing.objects.filter(pk=listing.pk).exists())
        self.assertTrue(User.objects.filter(pk=tenant.pk).exists())
        self.assertEqual(demo_counts()['users'], 1)    # nur der Besitzer des Inserats bleibt
        self.assertEqual(demo_counts()['listings'], 1)

    def test_refresh_recreates_the_same_amounts(self):
        before = demo_counts()
        run_seed('--refresh', '--yes', credentials_file=self.creds_path)
        self.assertEqual(demo_counts(), before)

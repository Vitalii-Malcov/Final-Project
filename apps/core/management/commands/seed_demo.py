"""Demo data for the project defense: python manage.py seed_demo

What the command creates (everything is made up, none of it are real people):
  * 35 users: 10 landlords, 20 tenants, 5 with both roles (never admin);
  * 50 listings in 12 German cities, all 5 housing types, active and inactive;
  * more than 100 bookings in all statuses (past, ongoing, future, expired requests);
  * reviews (1-5) only for completed stays;
  * view history of the listings and search history (this produces the "popular" listings and search keywords).

Properties:
  * Idempotent: a second run does not create anything twice (keys: email, listing address;
    bookings, views and searches are created only once per listing or user).
  * All data is calculated relative to today's date. New data for a new day:
    seed_demo --refresh (deletes only demo data and creates it again).
  * Demo data is clearly marked: the email domain DEMO_DOMAIN. --purge deletes only
    data that belongs to these users. Real users, the admin and other people's bookings stay.
  * The rules of the application apply here too: confirmed bookings of a listing never overlap,
    reviews exist only for confirmed, finished bookings, a tenant never books their own listing.
  * Only the three showcase accounts (landlord01, tenant01, both01) can sign in. Their passwords
    are generated randomly and written ONLY to a local file outside Git (never printed).
    All other demo users have an unusable password.
"""
import json
import os
import random
import secrets
import string
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from apps.bookings.choices.statuses import BookingStatus, CancelledBy
from apps.bookings.models import Booking
from apps.listings.choices.housing_types import HousingType
from apps.listings.models import Listing, ListingView, SearchQuery
from apps.reviews.models import Review
from apps.users.choices.roles import Role
from apps.users.models import User

# All demo users have an email with this domain. This is how --purge recognizes them safely.
DEMO_DOMAIN = 'demo.rental-housing.test'
SEED = 20261203  # fixed seed: the structure of the data is the same on every run

SHOWCASE = {'landlord': 'landlord01', 'tenant': 'tenant01', 'both': 'both01'}

FIRST_NAMES = [
    'Anna', 'Lukas', 'Mia', 'Jonas', 'Emma', 'Felix', 'Hannah', 'Paul', 'Lea', 'Leon', 'Sophie', 'Noah',
    'Marie', 'Elias', 'Laura', 'Finn', 'Clara', 'Ben', 'Julia', 'Maximilian', 'Lena', 'Tim', 'Nele', 'David',
    'Johanna', 'Moritz', 'Greta', 'Oskar', 'Frieda', 'Jakob', 'Ida', 'Theo', 'Katharina', 'Samuel', 'Pauline',
]
LAST_NAMES = [
    'Becker', 'Schneider', 'Fischer', 'Weber', 'Meyer', 'Wagner', 'Schulz', 'Hoffmann', 'Koch', 'Richter',
    'Klein', 'Wolf', 'Neumann', 'Schwarz', 'Zimmermann', 'Braun', 'Krüger', 'Hofmann', 'Lange', 'Schmitt',
    'Werner', 'Krause', 'Lehmann', 'Köhler', 'Herrmann', 'Walter', 'König', 'Mayer', 'Huber', 'Kaiser',
]

# City -> (districts, streets). The street names are made up.
CITIES = {
    'Berlin': (['Mitte', 'Prenzlauer Berg', 'Kreuzberg', 'Charlottenburg', 'Neukölln', 'Friedrichshain'],
               ['Lindenallee', 'Sonnenstraße', 'Gartenweg', 'Bahnhofstraße']),
    'Frankfurt': (['Westend', 'Sachsenhausen', 'Nordend', 'Bockenheim', 'Bornheim'],
                  ['Mainuferweg', 'Rosenstraße', 'Parkstraße', 'Eichenallee']),
    'Hamburg': (['Altona', 'Eimsbüttel', 'St. Pauli', 'Winterhude', 'Ottensen'],
                ['Hafenstraße', 'Elbblick', 'Birkenweg', 'Marktplatz']),
    'München': (['Schwabing', 'Haidhausen', 'Maxvorstadt', 'Sendling', 'Giesing'],
                ['Isarweg', 'Kastanienallee', 'Bergstraße', 'Ahornring']),
    'Köln': (['Ehrenfeld', 'Nippes', 'Lindenthal', 'Deutz', 'Sülz'],
             ['Domblick', 'Rheinufer', 'Schulstraße', 'Tannenweg']),
    'Düsseldorf': (['Altstadt', 'Pempelfort', 'Bilk', 'Oberkassel', 'Flingern'],
                   ['Rheinallee', 'Wiesenstraße', 'Ulmenweg', 'Brunnenplatz']),
    'Stuttgart': (['Mitte', 'West', 'Bad Cannstatt', 'Vaihingen'],
                  ['Weinbergstraße', 'Talstraße', 'Lindenhof', 'Hügelweg']),
    'Leipzig': (['Plagwitz', 'Connewitz', 'Gohlis', 'Zentrum'],
                ['Kanalweg', 'Messeallee', 'Rosental', 'Seestraße']),
    'Dresden': (['Neustadt', 'Blasewitz', 'Pieschen', 'Altstadt'],
                ['Elbhang', 'Schlossstraße', 'Heideweg', 'Gartenstraße']),
    'Nürnberg': (['Altstadt', 'Gostenhof', 'St. Johannis', 'Südstadt'],
                 ['Burgweg', 'Pegnitzufer', 'Fliederstraße', 'Mühlgasse']),
    'Hannover': (['List', 'Linden', 'Südstadt', 'Mitte'],
                 ['Maschseeweg', 'Eilenriede', 'Kirchstraße', 'Waldweg']),
    'Bremen': (['Schnoor', 'Viertel', 'Neustadt', 'Findorff'],
               ['Weserpromenade', 'Hafenkante', 'Rosenweg', 'Brinkstraße']),
}
CITY_ORDER = list(CITIES)

# Housing type -> (rooms from/to, price per night from/to, noun for the title)
TYPE_RULES = {
    HousingType.APARTMENT: ((1, 4), (70, 180), 'apartment'),
    HousingType.HOUSE: ((3, 7), (120, 320), 'house'),
    HousingType.STUDIO: ((1, 2), (45, 90), 'studio'),
    HousingType.ROOM: ((1, 1), (25, 60), 'room'),
    HousingType.TOWNHOUSE: ((3, 5), (110, 260), 'townhouse'),
}
ADJECTIVES = ['Bright', 'Cozy', 'Modern', 'Spacious', 'Quiet', 'Stylish', 'Sunny', 'Charming']
FEATURES = [
    'a sunny balcony', 'a fully equipped kitchen', 'fast Wi-Fi', 'a washing machine', 'a parking space',
    'access to a small garden', 'an elevator', 'pet friendly rules', 'underfloor heating', 'secure bike storage',
    'a quiet courtyard', 'good public transport connections', 'modern furniture', 'a dishwasher',
    'a workspace with a desk',
]
KEYWORDS = [  # search keyword -> weight (roughly how many different users search for it)
    ('berlin', 15), ('balcony', 12), ('garden', 10), ('studio', 9), ('furnished', 8), ('parking', 7),
    ('wi-fi', 6), ('quiet', 6), ('hamburg', 5), ('pet friendly', 4), ('münchen', 4), ('near station', 3),
    ('city centre', 3), ('kitchen', 2), ('frankfurt', 2),
]
REVIEW_TEXTS = {
    5: ['Perfect stay, the flat was spotless and the landlord very helpful.',
        'Exactly as described. Great location and a very comfortable bed.',
        'We loved it. Quiet, bright and everything we needed was there.'],
    4: ['Very good apartment, only the Wi-Fi was a bit slow in the evening.',
        'Nice place and friendly communication. Would book again.',
        'Clean and well located. Check-in was easy.'],
    3: ['Okay for the price. The flat is a bit dated but clean.',
        'Average stay. Good location, but street noise at night.'],
    2: ['The photos looked better than the real flat. Heating was not working well.'],
    1: ['Unfortunately the flat was not clean on arrival and the kitchen was incomplete.'],
}
RATING_WEIGHTS = [(5, 40), (4, 30), (3, 15), (2, 8), (1, 7)]

# Order of the owners: the first five get 4 listings each, the others 3 each.
OWNER_ORDER = ['landlord01', 'both01', 'landlord02', 'landlord03', 'landlord04', 'both02', 'landlord05',
               'landlord06', 'both03', 'landlord07', 'landlord08', 'both04', 'landlord09', 'landlord10', 'both05']
LISTING_COUNT = 50


# --------------------------------------------------------------------------------- Plan (no database)

@dataclass
class BookingSpec:
    tenant: str                 # name of the tenant (e.g. 'tenant03')
    start: int                  # days from today (negative = past)
    end: int
    status: str
    price_factor: Decimal = Decimal('1')   # < 1: the booking price used to be lower than today's
    review: tuple | None = None            # (rating, text, days after check-out)


@dataclass
class ListingSpec:
    owner: str
    title: str
    description: str
    city: str
    district: str
    address: str
    price: Decimal
    rooms: int
    housing_type: str
    is_active: bool
    bookings: list = field(default_factory=list)
    viewers: list = field(default_factory=list)   # (user name, days ago, hour)


@dataclass
class Plan:
    users: dict            # name -> (first name, last name, phone, roles)
    listings: list
    searches: dict         # user name -> [(search keyword, days ago)]


def email_for(name):
    return f'{name}@{DEMO_DOMAIN}'


def weighted(rng, pairs):
    items, weights = zip(*pairs)
    return rng.choices(items, weights=weights, k=1)[0]


def make_review(rng, days_after=None):
    rating = weighted(rng, RATING_WEIGHTS)
    return rating, rng.choice(REVIEW_TEXTS[rating]), days_after if days_after is not None else rng.randint(1, 7)


def build_users(rng):
    users = {}
    groups = [('landlord', 10, [Role.LANDLORD]), ('tenant', 20, [Role.TENANT]),
              ('both', 5, [Role.TENANT, Role.LANDLORD])]
    counter = 0
    for prefix, count, roles in groups:
        for number in range(1, count + 1):
            counter += 1
            first = FIRST_NAMES[(counter * 7) % len(FIRST_NAMES)]
            last = LAST_NAMES[(counter * 11) % len(LAST_NAMES)]
            phone = f'+49 170 0{counter:02d}{rng.randint(1000, 9999)}'  # made-up number
            users[f'{prefix}{number:02d}'] = (first, last, phone, roles)
    return users


def build_listing(rng, index):
    city = CITY_ORDER[index % len(CITY_ORDER)]
    districts, streets = CITIES[city]
    housing_type = HousingType.values[index % len(HousingType.values)]
    (rooms_lo, rooms_hi), (price_lo, price_hi), label = TYPE_RULES[housing_type]
    rooms = rng.randint(rooms_lo, rooms_hi)
    price = Decimal(rng.randrange(price_lo, price_hi)) + rng.choice([Decimal('0.00'), Decimal('0.50')])
    district = rng.choice(districts)
    features = ', '.join(rng.sample(FEATURES, 3))
    description = (
        f'A well-kept {label} with {rooms} room(s) in {district}, {city}. The place has {features}. '
        f'Supermarkets, cafes and a stop of public transport are only a few minutes away. '
        f'Ideal for business trips and city breaks; the building is quiet and the landlord is easy to reach.'
    )
    spec = ListingSpec(
        owner=OWNER_ORDER[index % len(OWNER_ORDER)],
        title=f'{rng.choice(ADJECTIVES)} {label} in {district}',
        description=description,
        city=city, district=district,
        address=f'{rng.choice(streets)} {10 + index}',  # the number makes the address unique (key)
        price=price, rooms=rooms, housing_type=housing_type,
        is_active=index % 6 != 5,   # every sixth listing is inactive (8 of 50)
    )
    return spec


def window_in_zone(rng, zone_start, zone_end, count):
    """Time windows [start, end) without overlap: the zone is divided into `count` sections."""
    size = (zone_end - zone_start) // count
    windows = []
    for part in range(count):
        length = rng.randint(2, 10)
        start = zone_start + part * size + rng.randint(0, max(size - length - 1, 0))
        windows.append((start, start + length))
    return windows


def pick_status(rng, kind):
    if kind == 'past':
        return weighted(rng, [(BookingStatus.CONFIRMED, 78), (BookingStatus.CANCELLED, 8),
                              (BookingStatus.PENDING, 9),    # expired request: never answered
                              (BookingStatus.REJECTED, 5)])
    return weighted(rng, [(BookingStatus.CONFIRMED, 50), (BookingStatus.PENDING, 28),
                          (BookingStatus.REJECTED, 10), (BookingStatus.CANCELLED, 12)])


def tenant_choices(users, owner):
    return [name for name, (_, _, _, roles) in users.items() if Role.TENANT in roles and name != owner]


def random_bookings(rng, users, spec, index):
    """Random, non-overlapping bookings for a listing."""
    tenants = tenant_choices(users, spec.owner)
    windows = [(s, e, 'past') for s, e in window_in_zone(rng, -150, -9, rng.randint(1, 3))]
    if spec.is_active:
        windows += [(s, e, 'future') for s, e in window_in_zone(rng, 9, 90, rng.randint(1, 2))]
        if index % 4 == 1:  # ongoing stay: today lies between check-in and check-out
            windows.append((-rng.randint(1, 4), rng.randint(2, 6), 'current'))
    bookings = []
    for start, end, kind in windows:
        status = BookingStatus.CONFIRMED if kind == 'current' else pick_status(rng, kind)
        booking = BookingSpec(
            tenant=rng.choice(tenants), start=start, end=end, status=status,
            price_factor=Decimal('0.90') if rng.random() < 0.25 else Decimal('1'),
        )
        # A review only for completed stays (confirmed and check-out is in the past).
        if kind == 'past' and status == BookingStatus.CONFIRMED and rng.random() < 0.6:
            booking.review = make_review(rng)
        bookings.append(booking)
    return bookings


def showcase_bookings_a(rng):
    """Fixed, planned bookings for the main listing (landlord01): every role of the flow is covered."""
    C, P, R, X = BookingStatus.CONFIRMED, BookingStatus.PENDING, BookingStatus.REJECTED, BookingStatus.CANCELLED
    return [
        BookingSpec('tenant01', -40, -35, C, review=(5, REVIEW_TEXTS[5][0], 2)),   # reviewed stay
        BookingSpec('tenant01', -25, -20, C),                                       # not reviewed: demo "write a review"
        BookingSpec('tenant02', -15, -10, C, review=(4, REVIEW_TEXTS[4][1], 3)),
        BookingSpec('tenant03', -2, 3, C),             # ongoing: cancellation after the deadline -> 409
        BookingSpec('tenant01', 20, 25, C),            # confirmed in the future: own cancellation before the deadline
        BookingSpec('tenant01', 40, 44, P),            # open requests with overlap:
        BookingSpec('tenant02', 42, 46, P),            #   confirming one request rejects the others
        BookingSpec('tenant03', 43, 45, P),            #   automatically
        BookingSpec('tenant04', -8, -5, P),            # expired request (check-in has already passed)
        BookingSpec('tenant05', 10, 13, R),            # rejected
        BookingSpec('tenant01', 30, 32, X),            # cancelled by the tenant
    ]


def showcase_bookings_b():
    """Second listing (landlord01): requests for the demo of the parallel confirmation."""
    P = BookingStatus.PENDING
    return [
        BookingSpec('tenant04', 50, 54, P),
        BookingSpec('tenant05', 52, 56, P),
        BookingSpec('tenant06', -30, -26, BookingStatus.CONFIRMED, review=(5, REVIEW_TEXTS[5][2], 1)),
        # Completed, never reviewed and older than REVIEW_PERIOD_DAYS: reviewing it gives 409 (review period ended).
        BookingSpec('tenant01', -70, -65, BookingStatus.CONFIRMED),
    ]


def build_views(rng, users, specs):
    """View history. The main listings are clearly the most popular; repeated views by one user count once."""
    viewer_names = list(users)
    for index, spec in enumerate(specs):
        pool = [name for name in viewer_names if name != spec.owner]
        distinct = int(min(rng.expovariate(1 / 6), 22))
        if index == 0:
            distinct = 28
        elif index == 15:
            distinct = 24
        if not spec.is_active:
            distinct = min(distinct, 4)
        for name in rng.sample(pool, min(distinct, len(pool))):
            for _ in range(rng.choice([1, 1, 2, 3])):  # the same user views the listing several times
                spec.viewers.append((name, rng.randint(0, 45), rng.randint(8, 22)))


def build_searches(rng, users):
    searches = {}
    names = list(users)
    for keyword, weight in KEYWORDS:
        for name in rng.sample(names, min(weight, len(names))):
            searches.setdefault(name, []).extend(
                (keyword, rng.randint(0, 60)) for _ in range(rng.choice([1, 1, 2])))
    for keyword, days in [('berlin', 1), ('balcony', 1), ('studio', 4), ('garden', 9), ('city centre', 12),
                          ('furnished', 20)]:
        searches.setdefault('tenant01', []).append((keyword, days))
    return searches


def build_plan():
    rng = random.Random(SEED)
    users = build_users(rng)
    specs = []
    for index in range(LISTING_COUNT):
        spec = build_listing(rng, index)
        if index == 0:  # main listing of the demo: fixed texts, matching the examples in Swagger
            spec.title = 'Bright flat near Alexanderplatz'
            spec.description = ('Two bright rooms with a sunny balcony, a fully equipped kitchen and fast Wi-Fi, '
                                'five minutes from the subway. Quiet courtyard in the centre of Berlin.')
            spec.city, spec.district, spec.address = 'Berlin', 'Mitte', 'Karl-Liebknecht-Straße 12'
            spec.price, spec.rooms, spec.housing_type = Decimal('85.00'), 2, HousingType.APARTMENT
            spec.is_active = True
            spec.bookings = showcase_bookings_a(rng)
        elif index == 15:
            spec.title = 'Quiet studio for the review period demo'  # fixed title: Postman and Swagger look it up
            spec.is_active = True
            spec.bookings = showcase_bookings_b()
        else:
            spec.bookings = random_bookings(rng, users, spec, index)
        specs.append(spec)
    build_views(rng, users, specs)
    return Plan(users=users, listings=specs, searches=build_searches(rng, users))


# --------------------------------------------------------------------------------- Apply (database)

def aware(day, hour, minute=0):
    return timezone.make_aware(datetime.combine(day, time(hour, minute)))


def cap_now(moment):
    """Timestamps must not lie in the future (the creation time of a request is always in the past)."""
    return min(moment, timezone.now() - timedelta(minutes=5))


class Command(BaseCommand):
    help = 'Creates made-up demo data (idempotent). --purge deletes only demo data.'

    def add_arguments(self, parser):
        parser.add_argument('--purge', action='store_true',
                            help='Delete only demo data (users with an email @%s and everything that belongs to them).' % DEMO_DOMAIN)
        parser.add_argument('--refresh', action='store_true', help='Delete the demo data first, then create it again.')
        parser.add_argument('--yes', action='store_true', help='Confirmation for --purge/--refresh.')
        parser.add_argument('--credentials-file', help='JSON file with the passwords of the showcase accounts. '
                            'If it does not exist, it is created (mode 600) with random passwords.')
        parser.add_argument('--credentials-stdin', action='store_true',
                            help='Read the passwords as JSON from stdin (e.g. on the server over SSH).')

    def handle(self, *args, **options):
        if (options['purge'] or options['refresh']) and not options['yes']:
            raise CommandError('Pass --yes to delete. Only demo data is deleted (@%s).' % DEMO_DOMAIN)
        if options['purge']:
            self.report('Deleted', self.purge())
            return
        # Load the passwords before deleting: on an error nothing should be lost.
        passwords = self.load_passwords(options)
        if options['refresh']:
            self.report('Deleted', self.purge())
        created = self.seed(build_plan(), passwords)
        self.report('Created', created)
        self.stdout.write(self.style.SUCCESS('Demo data is ready. Totals: ' + self.totals()))

    # ----------------------------------------------------------------------------- Passwords
    def load_passwords(self, options):
        """Passwords of the three showcase accounts: from a file/stdin or generated randomly. Never printed."""
        if options['credentials_stdin']:
            return self.parse_credentials(sys.stdin.read())
        path = options['credentials_file']
        if path and os.path.exists(path):
            with open(path, encoding='utf-8') as handle:
                return self.parse_credentials(handle.read())
        if self.showcase_users_exist():
            return {}  # the accounts already exist: their passwords stay unchanged
        if not path:
            raise CommandError('The showcase accounts are missing. Pass --credentials-file PATH (outside Git) '
                               'or --credentials-stdin to say where the passwords come from.')
        alphabet = string.ascii_letters + string.digits
        data = {role: {'email': email_for(name), 'password': ''.join(secrets.choice(alphabet) for _ in range(20))}
                for role, name in SHOWCASE.items()}
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # only the owner may read
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2)
        self.stdout.write(f'The passwords of the showcase accounts were saved to {path} (do not put it into Git).')
        return self.parse_credentials(json.dumps(data))

    @staticmethod
    def parse_credentials(text):
        try:
            data = json.loads(text)
            return {name: data[role]['password'] for role, name in SHOWCASE.items()}
        except (ValueError, KeyError, TypeError) as exc:
            raise CommandError('Invalid format of the credentials (expected: landlord/tenant/both with password).') from exc

    @staticmethod
    def showcase_users_exist():
        return User.objects.filter(email__in=[email_for(n) for n in SHOWCASE.values()]).count() == len(SHOWCASE)

    # ----------------------------------------------------------------------------- Creating
    @transaction.atomic
    def seed(self, plan, passwords):
        """Creates everything in ONE transaction: on an error the database stays unchanged."""
        created = Counter()
        today = timezone.localdate()

        users = {}
        for name, (first, last, phone, roles) in plan.users.items():
            user = User.objects.filter(email=email_for(name)).first()
            if user is None:
                # Only the showcase accounts get a password; otherwise it is unusable (no login possible).
                user = User.objects.create_user(email_for(name), password=passwords.get(name), first_name=first,
                                                last_name=last, phone=phone)
                created['users'] += 1
            user.add_roles(*roles)  # idempotent
            users[name] = user

        for spec in plan.listings:
            listing, was_created = Listing.objects.get_or_create(
                owner=users[spec.owner], address=spec.address,
                defaults=dict(title=spec.title, description=spec.description, city=spec.city,
                              district=spec.district, price=spec.price, rooms=spec.rooms,
                              housing_type=spec.housing_type, is_active=spec.is_active),
            )
            created['listings'] += was_created
            self.create_bookings(listing, spec, users, today, created)
            self.create_views(listing, spec, users, today, created)

        self.create_searches(plan, users, today, created)
        return created

    @staticmethod
    def create_bookings(listing, spec, users, today, created):
        """Bookings and reviews of a listing. If the listing already has bookings, nothing happens."""
        if Booking.objects.filter(listing=listing).exists():
            return
        bookings, reviews, stamps = [], [], {}
        for item in spec.bookings:
            start, end = today + timedelta(days=item.start), today + timedelta(days=item.end)
            # Booking price = price at the time of booking; with price_factor < 1 it used to be lower.
            price = max((listing.price * item.price_factor).quantize(Decimal('0.01')), Decimal('1'))
            lead = 3 + abs(item.start * 7 + item.end) % 25          # requested this many days before check-in
            created_at = cap_now(aware(start - timedelta(days=lead), 9 + abs(item.end) % 10))
            updated_at = created_at if item.status == BookingStatus.PENDING else cap_now(
                created_at + timedelta(hours=1 + abs(item.start) % 40))
            booking = Booking(listing=listing, tenant=users[item.tenant], start_date=start, end_date=end,
                              price_per_night=price, status=item.status,
                              # Demo cancellations come from the tenant (the DB requires a value).
                              cancelled_by=CancelledBy.TENANT if item.status == BookingStatus.CANCELLED else None)
            stamps[id(booking)] = (created_at, updated_at)
            bookings.append(booking)
            if item.review:
                if not (item.status == BookingStatus.CONFIRMED and item.end < 0):
                    raise CommandError('Internal error: a review is allowed only for completed stays.')
                rating, comment, days_after = item.review
                review = Review(booking=booking, rating=rating, comment=comment)
                stamp = cap_now(aware(end + timedelta(days=days_after), 10))
                stamps[id(review)] = (stamp, stamp)
                reviews.append(review)
        # auto_now_add/auto_now overwrite the times on creation; afterwards bulk_update sets the past.
        Booking.objects.bulk_create(bookings)
        Review.objects.bulk_create(reviews)
        for row in bookings + reviews:
            row.created_at, row.updated_at = stamps[id(row)]
        Booking.objects.bulk_update(bookings, ['created_at', 'updated_at'])
        Review.objects.bulk_update(reviews, ['created_at', 'updated_at'])
        created['bookings'] += len(bookings)
        created['reviews'] += len(reviews)

    @staticmethod
    def create_views(listing, spec, users, today, created):
        if ListingView.objects.filter(listing=listing, user__email__endswith='@' + DEMO_DOMAIN).exists():
            return
        rows, moments = [], []
        for name, days_ago, hour in spec.viewers:
            rows.append(ListingView(listing=listing, user=users[name]))
            moments.append(cap_now(aware(today - timedelta(days=days_ago), hour)))
        ListingView.objects.bulk_create(rows)
        for row, moment in zip(rows, moments):
            row.viewed_at = moment
        ListingView.objects.bulk_update(rows, ['viewed_at'])
        created['views'] += len(rows)

    @staticmethod
    def create_searches(plan, users, today, created):
        for name, items in plan.searches.items():
            if SearchQuery.objects.filter(user=users[name]).exists():
                continue
            rows = [SearchQuery(keyword=keyword, user=users[name]) for keyword, _ in items]
            SearchQuery.objects.bulk_create(rows)
            for row, (_, days_ago) in zip(rows, items):
                row.created_at = cap_now(aware(today - timedelta(days=days_ago), 12, 30))
            SearchQuery.objects.bulk_update(rows, ['created_at'])
            created['searches'] += len(rows)

    # ----------------------------------------------------------------------------- Deleting
    @transaction.atomic
    def purge(self):
        """Deletes ONLY demo data. Order because of PROTECT: reviews, bookings, listings, users.

        Safety rules:
          * Only users with an email @DEMO_DOMAIN, never staff or superusers.
          * Bookings are deleted only if the tenant AND the landlord are demo users. If a real
            user booked a demo listing, the listing and the booking are kept (bookings are history).
          * A demo user with leftover bookings or listings is not deleted either.
        """
        deleted = Counter()
        demo_users = User.objects.filter(email__endswith='@' + DEMO_DOMAIN, is_staff=False, is_superuser=False)
        ids = list(demo_users.values_list('pk', flat=True))
        if not ids:
            return deleted

        def count(result, model):
            return result[1].get(model._meta.label, 0)

        own_bookings = Booking.objects.filter(tenant_id__in=ids, listing__owner_id__in=ids)
        deleted['reviews'] = count(Review.objects.filter(booking__in=own_bookings).delete(), Review)
        deleted['bookings'] = count(own_bookings.delete(), Booking)

        removable = Listing.objects.filter(owner_id__in=ids, bookings__isnull=True)
        result = removable.delete()   # CASCADE: the view history of these listings
        deleted['listings'] = count(result, Listing)
        deleted['views'] = count(result, ListingView)

        deleted['searches'] = count(SearchQuery.objects.filter(user_id__in=ids).delete(), SearchQuery)
        OutstandingToken.objects.filter(user_id__in=ids).delete()   # BlacklistedToken follows through CASCADE

        removable_users = demo_users.filter(bookings__isnull=True, listings__isnull=True)
        deleted['users'] = count(removable_users.delete(), User)
        kept = demo_users.count()
        if kept:
            self.stdout.write(self.style.WARNING(
                f'{kept} demo users were kept because they still have listings or bookings with real data.'))
        return deleted

    # ----------------------------------------------------------------------------- Output
    def report(self, title, counter):
        parts = ', '.join(f'{key}={counter[key]}' for key in
                          ('users', 'listings', 'bookings', 'reviews', 'views', 'searches'))
        self.stdout.write(f'{title}: {parts}')

    @staticmethod
    def totals():
        users = User.objects.filter(email__endswith='@' + DEMO_DOMAIN)
        return (f'users={users.count()}, listings={Listing.objects.filter(owner__in=users).count()}, '
                f'bookings={Booking.objects.filter(listing__owner__in=users).count()}, '
                f'reviews={Review.objects.filter(booking__listing__owner__in=users).count()}, '
                f'views={ListingView.objects.filter(listing__owner__in=users).count()}, '
                f'searches={SearchQuery.objects.filter(user__in=users).count()}')

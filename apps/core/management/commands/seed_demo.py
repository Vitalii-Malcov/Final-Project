"""Demo-Daten für die Verteidigung: python manage.py seed_demo

Was die Kommando erzeugt (alles erfunden, nichts davon sind echte Personen):
  * 35 Nutzer: 10 Vermieter, 20 Mieter, 5 mit beiden Rollen (nie Admin);
  * 50 Inserate in 12 deutschen Städten, alle 5 Wohnungstypen, aktive und inaktive;
  * mehr als 100 Buchungen in allen Status (vergangen, laufend, zukünftig, abgelaufene Anfragen);
  * Bewertungen (1-5) nur für abgeschlossene Aufenthalte;
  * Aufrufverlauf der Inserate und Suchverlauf (daraus entstehen "beliebte" Inserate und Suchbegriffe).

Eigenschaften:
  * Idempotent: ein zweiter Lauf legt nichts doppelt an (Schlüssel: E-Mail, Adresse des Inserats;
    Buchungen, Aufrufe und Suchen werden pro Inserat bzw. Nutzer nur einmal erzeugt).
  * Alle Daten sind relativ zum heutigen Datum berechnet. Neue Daten für einen neuen Tag:
    seed_demo --refresh (löscht nur Demo-Daten und erzeugt sie neu).
  * Demo-Daten sind eindeutig markiert: E-Mail-Domain DEMO_DOMAIN. --purge löscht ausschließlich
    Daten, die zu diesen Nutzern gehören. Echte Nutzer, der Admin und fremde Buchungen bleiben.
  * Die Regeln der Anwendung gelten auch hier: bestätigte Buchungen eines Inserats überlappen nie,
    Bewertungen gibt es nur für bestätigte, beendete Buchungen, ein Mieter bucht nie sein eigenes Inserat.
  * Nur die drei Showcase-Konten (landlord01, tenant01, both01) können sich anmelden. Ihre Passwörter
    werden zufällig erzeugt und NUR in eine lokale Datei außerhalb von Git geschrieben (nie ausgegeben).
    Alle anderen Demo-Nutzer haben ein unbenutzbares Passwort.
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

# Alle Demo-Nutzer haben eine E-Mail mit dieser Domain. Daran erkennt --purge sie sicher.
DEMO_DOMAIN = 'demo.rental-housing.test'
SEED = 20261203  # fester Startwert: die Struktur der Daten ist bei jedem Lauf gleich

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

# Stadt -> (Stadtteile, Straßen). Die Straßennamen sind erfunden.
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

# Wohnungstyp -> (Zimmer von/bis, Preis pro Nacht von/bis, Artikel für den Titel)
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
KEYWORDS = [  # Suchbegriff -> Gewicht (wie viele verschiedene Nutzer ihn ungefähr suchen)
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

# Reihenfolge der Besitzer: die ersten fünf bekommen je 4 Inserate, die anderen je 3.
OWNER_ORDER = ['landlord01', 'both01', 'landlord02', 'landlord03', 'landlord04', 'both02', 'landlord05',
               'landlord06', 'both03', 'landlord07', 'landlord08', 'both04', 'landlord09', 'landlord10', 'both05']
LISTING_COUNT = 50


# --------------------------------------------------------------------------------- Plan (ohne Datenbank)

@dataclass
class BookingSpec:
    tenant: str                 # Name des Mieters (z. B. 'tenant03')
    start: int                  # Tage ab heute (negativ = Vergangenheit)
    end: int
    status: str
    price_factor: Decimal = Decimal('1')   # < 1: Preis der Buchung war früher niedriger als der heutige
    review: tuple | None = None            # (Bewertung, Text, Tage nach Abreise)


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
    viewers: list = field(default_factory=list)   # (Nutzername, Tage her, Stunde)


@dataclass
class Plan:
    users: dict            # Name -> (Vorname, Nachname, Telefon, Rollen)
    listings: list
    searches: dict         # Nutzername -> [(Suchbegriff, Tage her)]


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
            phone = f'+49 170 0{counter:02d}{rng.randint(1000, 9999)}'  # erfundene Nummer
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
        address=f'{rng.choice(streets)} {10 + index}',  # die Nummer macht die Adresse eindeutig (Schlüssel)
        price=price, rooms=rooms, housing_type=housing_type,
        is_active=index % 6 != 5,   # jedes sechste Inserat ist inaktiv (8 von 50)
    )
    return spec


def window_in_zone(rng, zone_start, zone_end, count):
    """Zeitfenster [start, end) ohne Überschneidung: die Zone wird in `count` Abschnitte geteilt."""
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
                              (BookingStatus.PENDING, 9),    # abgelaufene Anfrage: nie beantwortet
                              (BookingStatus.REJECTED, 5)])
    return weighted(rng, [(BookingStatus.CONFIRMED, 50), (BookingStatus.PENDING, 28),
                          (BookingStatus.REJECTED, 10), (BookingStatus.CANCELLED, 12)])


def tenant_choices(users, owner):
    return [name for name, (_, _, _, roles) in users.items() if Role.TENANT in roles and name != owner]


def random_bookings(rng, users, spec, index):
    """Zufällige, sich nicht überschneidende Buchungen für ein Inserat."""
    tenants = tenant_choices(users, spec.owner)
    windows = [(s, e, 'past') for s, e in window_in_zone(rng, -150, -9, rng.randint(1, 3))]
    if spec.is_active:
        windows += [(s, e, 'future') for s, e in window_in_zone(rng, 9, 90, rng.randint(1, 2))]
        if index % 4 == 1:  # laufender Aufenthalt: heute liegt zwischen Ankunft und Abreise
            windows.append((-rng.randint(1, 4), rng.randint(2, 6), 'current'))
    bookings = []
    for start, end, kind in windows:
        status = BookingStatus.CONFIRMED if kind == 'current' else pick_status(rng, kind)
        booking = BookingSpec(
            tenant=rng.choice(tenants), start=start, end=end, status=status,
            price_factor=Decimal('0.90') if rng.random() < 0.25 else Decimal('1'),
        )
        # Bewertung nur für abgeschlossene Aufenthalte (bestätigt und Abreise liegt in der Vergangenheit).
        if kind == 'past' and status == BookingStatus.CONFIRMED and rng.random() < 0.6:
            booking.review = make_review(rng)
        bookings.append(booking)
    return bookings


def showcase_bookings_a(rng):
    """Fest geplante Buchungen für das Hauptinserat (landlord01): jede Rolle des Ablaufs ist belegt."""
    C, P, R, X = BookingStatus.CONFIRMED, BookingStatus.PENDING, BookingStatus.REJECTED, BookingStatus.CANCELLED
    return [
        BookingSpec('tenant01', -40, -35, C, review=(5, REVIEW_TEXTS[5][0], 2)),   # bewerteter Aufenthalt
        BookingSpec('tenant01', -25, -20, C),                                       # unbewertet: Demo "Bewertung schreiben"
        BookingSpec('tenant02', -15, -10, C, review=(4, REVIEW_TEXTS[4][1], 3)),
        BookingSpec('tenant03', -2, 3, C),             # laufend: Stornierung nach Frist -> 409
        BookingSpec('tenant01', 20, 25, C),            # zukünftig bestätigt: eigene Stornierung vor der Frist
        BookingSpec('tenant01', 40, 44, P),            # offene Anfragen mit Überschneidung:
        BookingSpec('tenant02', 42, 46, P),            #   Bestätigung einer Anfrage lehnt die anderen
        BookingSpec('tenant03', 43, 45, P),            #   automatisch ab
        BookingSpec('tenant04', -8, -5, P),            # abgelaufene Anfrage (Ankunft schon vorbei)
        BookingSpec('tenant05', 10, 13, R),            # abgelehnt
        BookingSpec('tenant01', 30, 32, X),            # vom Mieter storniert
    ]


def showcase_bookings_b():
    """Zweites Inserat (landlord01): Anfragen für die Demo der parallelen Bestätigung."""
    P = BookingStatus.PENDING
    return [
        BookingSpec('tenant04', 50, 54, P),
        BookingSpec('tenant05', 52, 56, P),
        BookingSpec('tenant06', -30, -26, BookingStatus.CONFIRMED, review=(5, REVIEW_TEXTS[5][2], 1)),
        # Completed, never reviewed and older than REVIEW_PERIOD_DAYS: reviewing it gives 409 (review period ended).
        BookingSpec('tenant01', -70, -65, BookingStatus.CONFIRMED),
    ]


def build_views(rng, users, specs):
    """Aufrufverlauf. Die Hauptinserate sind klar am beliebtesten; Wiederholungen eines Nutzers zählen einmal."""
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
            for _ in range(rng.choice([1, 1, 2, 3])):  # derselbe Nutzer sieht das Inserat mehrfach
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
        if index == 0:  # Hauptinserat der Demo: feste Texte, passend zu den Beispielen in Swagger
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


# --------------------------------------------------------------------------------- Anwenden (Datenbank)

def aware(day, hour, minute=0):
    return timezone.make_aware(datetime.combine(day, time(hour, minute)))


def cap_now(moment):
    """Zeitstempel dürfen nicht in der Zukunft liegen (Erstellungszeit einer Anfrage ist immer vergangen)."""
    return min(moment, timezone.now() - timedelta(minutes=5))


class Command(BaseCommand):
    help = 'Erzeugt erfundene Demo-Daten (idempotent). --purge löscht ausschließlich Demo-Daten.'

    def add_arguments(self, parser):
        parser.add_argument('--purge', action='store_true',
                            help='Nur Demo-Daten löschen (Nutzer mit E-Mail @%s und alles, was ihnen gehört).' % DEMO_DOMAIN)
        parser.add_argument('--refresh', action='store_true', help='Erst Demo-Daten löschen, dann neu erzeugen.')
        parser.add_argument('--yes', action='store_true', help='Bestätigung für --purge/--refresh.')
        parser.add_argument('--credentials-file', help='JSON-Datei mit den Passwörtern der Showcase-Konten. '
                            'Existiert sie nicht, wird sie (Rechte 600) mit zufälligen Passwörtern angelegt.')
        parser.add_argument('--credentials-stdin', action='store_true',
                            help='Passwörter als JSON von stdin lesen (z. B. auf dem Server per SSH).')

    def handle(self, *args, **options):
        if (options['purge'] or options['refresh']) and not options['yes']:
            raise CommandError('Zum Löschen --yes angeben. Es werden nur Demo-Daten gelöscht (@%s).' % DEMO_DOMAIN)
        if options['purge']:
            self.report('Gelöscht', self.purge())
            return
        # Passwörter vor dem Löschen laden: bei einem Fehler soll nichts verloren gehen.
        passwords = self.load_passwords(options)
        if options['refresh']:
            self.report('Gelöscht', self.purge())
        created = self.seed(build_plan(), passwords)
        self.report('Neu angelegt', created)
        self.stdout.write(self.style.SUCCESS('Demo-Daten sind bereit. Gesamtstand: ' + self.totals()))

    # ----------------------------------------------------------------------------- Passwörter
    def load_passwords(self, options):
        """Passwörter der drei Showcase-Konten: aus Datei/stdin oder zufällig erzeugt. Nie ausgeben."""
        if options['credentials_stdin']:
            return self.parse_credentials(sys.stdin.read())
        path = options['credentials_file']
        if path and os.path.exists(path):
            with open(path, encoding='utf-8') as handle:
                return self.parse_credentials(handle.read())
        if self.showcase_users_exist():
            return {}  # Konten gibt es schon: ihre Passwörter bleiben unverändert
        if not path:
            raise CommandError('Showcase-Konten fehlen. Mit --credentials-file PFAD (außerhalb von Git) '
                               'oder --credentials-stdin angeben, woher die Passwörter kommen.')
        alphabet = string.ascii_letters + string.digits
        data = {role: {'email': email_for(name), 'password': ''.join(secrets.choice(alphabet) for _ in range(20))}
                for role, name in SHOWCASE.items()}
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # nur der Besitzer darf lesen
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2)
        self.stdout.write(f'Passwörter der Showcase-Konten wurden in {path} gespeichert (nicht in Git ablegen).')
        return self.parse_credentials(json.dumps(data))

    @staticmethod
    def parse_credentials(text):
        try:
            data = json.loads(text)
            return {name: data[role]['password'] for role, name in SHOWCASE.items()}
        except (ValueError, KeyError, TypeError) as exc:
            raise CommandError('Ungültiges Format der Zugangsdaten (erwartet: landlord/tenant/both mit password).') from exc

    @staticmethod
    def showcase_users_exist():
        return User.objects.filter(email__in=[email_for(n) for n in SHOWCASE.values()]).count() == len(SHOWCASE)

    # ----------------------------------------------------------------------------- Erzeugen
    @transaction.atomic
    def seed(self, plan, passwords):
        """Legt alles in EINER Transaktion an: bei einem Fehler bleibt die Datenbank unverändert."""
        created = Counter()
        today = timezone.localdate()

        users = {}
        for name, (first, last, phone, roles) in plan.users.items():
            user = User.objects.filter(email=email_for(name)).first()
            if user is None:
                # Nur Showcase-Konten bekommen ein Passwort; sonst ist es unbenutzbar (kein Login möglich).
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
        """Buchungen und Bewertungen eines Inserats. Hat das Inserat schon Buchungen, passiert nichts."""
        if Booking.objects.filter(listing=listing).exists():
            return
        bookings, reviews, stamps = [], [], {}
        for item in spec.bookings:
            start, end = today + timedelta(days=item.start), today + timedelta(days=item.end)
            # Preis der Buchung = Preis zum Buchungszeitpunkt; bei price_factor < 1 war er früher niedriger.
            price = max((listing.price * item.price_factor).quantize(Decimal('0.01')), Decimal('1'))
            lead = 3 + abs(item.start * 7 + item.end) % 25          # so viele Tage vor Ankunft angefragt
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
                    raise CommandError('Interner Fehler: Bewertung nur für abgeschlossene Aufenthalte erlaubt.')
                rating, comment, days_after = item.review
                review = Review(booking=booking, rating=rating, comment=comment)
                stamp = cap_now(aware(end + timedelta(days=days_after), 10))
                stamps[id(review)] = (stamp, stamp)
                reviews.append(review)
        # auto_now_add/auto_now überschreiben die Zeiten beim Anlegen; danach setzt bulk_update die Vergangenheit.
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

    # ----------------------------------------------------------------------------- Löschen
    @transaction.atomic
    def purge(self):
        """Löscht NUR Demo-Daten. Reihenfolge wegen PROTECT: Bewertungen, Buchungen, Inserate, Nutzer.

        Sicherheitsregeln:
          * Nur Nutzer mit E-Mail @DEMO_DOMAIN, nie Mitarbeiter oder Superuser.
          * Buchungen werden nur gelöscht, wenn Mieter UND Vermieter Demo-Nutzer sind. Hat ein echter
            Nutzer ein Demo-Inserat gebucht, bleiben Inserat und Buchung erhalten (Buchungen sind Historie).
          * Ein Demo-Nutzer mit übrig gebliebenen Buchungen oder Inseraten wird ebenfalls nicht gelöscht.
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
        result = removable.delete()   # CASCADE: Aufrufverlauf dieser Inserate
        deleted['listings'] = count(result, Listing)
        deleted['views'] = count(result, ListingView)

        deleted['searches'] = count(SearchQuery.objects.filter(user_id__in=ids).delete(), SearchQuery)
        OutstandingToken.objects.filter(user_id__in=ids).delete()   # BlacklistedToken folgt per CASCADE

        removable_users = demo_users.filter(bookings__isnull=True, listings__isnull=True)
        deleted['users'] = count(removable_users.delete(), User)
        kept = demo_users.count()
        if kept:
            self.stdout.write(self.style.WARNING(
                f'{kept} Demo-Nutzer bleiben erhalten, weil sie noch Inserate oder Buchungen mit echten Daten haben.'))
        return deleted

    # ----------------------------------------------------------------------------- Ausgabe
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

from django.db import IntegrityError, transaction
from django.test import override_settings
from rest_framework.test import APIClient

from apps.bookings.choices.statuses import BookingStatus
from apps.core.tests import (
    API,
    BaseAPITestCase,
    client_for,
    make_booking,
    make_listing,
    make_review,
    make_user,
)
from apps.listings.models import Listing
from apps.reviews.models import Review
from apps.users.choices.roles import Role

GOOD = {'rating': 5, 'comment': 'Wonderful flat, very clean and quiet.'}


def reviews_url(listing):
    return f'{API}listings/{listing.pk}/reviews/'


class ReviewTestBase(BaseAPITestCase):
    def setUp(self):
        self.landlord = make_user('landlord@example.com', Role.LANDLORD)
        self.guest = make_user('guest@example.com')      # stayed: a completed confirmed booking
        self.guest2 = make_user('guest2@example.com')
        self.stranger = make_user('stranger@example.com')  # no bookings
        self.listing = make_listing(self.landlord)
        self.stay = make_booking(self.listing, self.guest, -10, -7, BookingStatus.CONFIRMED)

    def post(self, user, body=None, listing=None):
        return client_for(user).post(reviews_url(listing or self.listing), body or GOOD, format='json')


class ReviewCreateTests(ReviewTestBase):
    def test_tenant_with_completed_stay_can_review(self):
        response = self.post(self.guest)
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual((body['rating'], body['comment']), (5, GOOD['comment']))
        self.assertEqual((body['listing'], body['author']['id']), (str(self.listing.pk), str(self.guest.pk)))
        self.assertNotIn('email', body['author'])

    def test_review_is_linked_to_the_completed_booking(self):
        review = Review.objects.get(pk=self.post(self.guest).json()['id'])
        self.assertEqual(review.booking, self.stay)

    def test_body_cannot_set_author_or_listing(self):
        other_listing = make_listing(self.landlord, title='Other listing')
        response = self.post(self.guest, {**GOOD, 'author': str(self.guest2.pk), 'listing': str(other_listing.pk)})
        self.assertEqual(response.status_code, 201)
        review = Review.objects.get()
        self.assertEqual((review.author, review.listing), (self.guest, self.listing))

    def test_stay_ending_today_counts_as_completed(self):
        make_booking(make_listing(self.landlord, title='Ends today'), self.guest2, -3, 0, BookingStatus.CONFIRMED)
        listing = Listing.objects.get(title='Ends today')
        self.assertEqual(self.post(self.guest2, listing=listing).status_code, 201)

    def test_roles_and_authentication(self):
        self.assertEqual(self.post(self.landlord).status_code, 403)
        self.assertEqual(APIClient().post(reviews_url(self.listing), GOOD, format='json').status_code, 401)

    def test_no_booking_means_no_review(self):
        self.assertEqual(self.post(self.stranger).status_code, 403)

    def test_only_a_completed_confirmed_booking_qualifies(self):
        cases = {
            'future confirmed': (5, 8, BookingStatus.CONFIRMED),
            'ongoing confirmed': (-2, 3, BookingStatus.CONFIRMED),
            'past pending': (-10, -7, BookingStatus.PENDING),
            'past cancelled': (-10, -7, BookingStatus.CANCELLED),
            'past rejected': (-10, -7, BookingStatus.REJECTED),
        }
        for label, (start, end, status_) in cases.items():
            with self.subTest(label):
                user = make_user(f'{label.replace(" ", "")}@example.com')
                make_booking(self.listing, user, start, end, status_)
                self.assertEqual(self.post(user).status_code, 403)
        self.assertEqual(Review.objects.count(), 0)

    def test_completed_stay_on_another_listing_is_not_enough(self):
        other = make_listing(self.landlord, title='Another one')
        user = make_user('elsewhere@example.com')
        make_booking(other, user, -10, -7, BookingStatus.CONFIRMED)
        self.assertEqual(self.post(user).status_code, 403)       # did not stay at our listing
        self.assertEqual(self.post(user, listing=other).status_code, 201)

    def test_one_review_per_stay(self):
        self.assertEqual(self.post(self.guest).status_code, 201)
        response = self.post(self.guest, {'rating': 1, 'comment': 'second attempt'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Review.objects.count(), 1)

    def test_review_period_boundary(self):
        # The default period is 30 days after check-out; the 30th day itself still counts.
        late = make_listing(self.landlord, title='Late listing')
        make_booking(late, self.guest, -35, -31, BookingStatus.CONFIRMED)   # ended 31 days ago
        response = self.post(self.guest, listing=late)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'],
                         'The review period for your stays at this listing has ended.')
        self.assertEqual(Review.objects.count(), 0)

        ok = make_listing(self.landlord, title='On time listing')
        make_booking(ok, self.guest, -34, -30, BookingStatus.CONFIRMED)     # ended 30 days ago
        self.assertEqual(self.post(self.guest, listing=ok).status_code, 201)

    def test_review_period_boundaries_by_days_since_check_out(self):
        # (days since check-out, expected status): the check-out day itself and 29 and 30 days are in time.
        for days_since, expected in ((0, 201), (29, 201), (30, 201), (31, 409)):
            with self.subTest(days_since=days_since):
                listing = make_listing(self.landlord, title=f'Listing {days_since}')
                stay = make_booking(listing, self.guest, -days_since - 3, -days_since, BookingStatus.CONFIRMED)
                self.assertEqual(self.post(self.guest, listing=listing).status_code, expected)
                self.assertEqual(Review.objects.filter(booking=stay).count(), 1 if expected == 201 else 0)

    def test_several_stays_review_the_latest_one_in_time(self):
        make_booking(self.listing, self.guest, -50, -45, BookingStatus.CONFIRMED)  # expired
        recent = make_booking(self.listing, self.guest, -20, -15, BookingStatus.CONFIRMED)
        middle = make_booking(self.listing, self.guest, -35, -29, BookingStatus.CONFIRMED)  # ended 29 days ago
        self.assertEqual(self.post(self.guest).status_code, 201)   # setUp stay (ended 7 days ago) is the latest
        self.assertEqual(self.post(self.guest).status_code, 201)   # then the 15-day-old one
        self.assertEqual(self.post(self.guest).status_code, 201)   # then the 29-day-old one
        self.assertEqual(self.post(self.guest).status_code, 409)   # the 45-day-old one is out of time
        self.assertEqual(Review.objects.filter(booking__in=[self.stay, recent, middle]).count(), 3)

    @override_settings(REVIEW_PERIOD_DAYS=5)
    def test_period_is_configurable(self):
        self.assertEqual(self.post(self.guest).status_code, 409)   # the setUp stay ended 7 days ago

    def test_old_stay_does_not_block_a_recent_one(self):
        make_booking(self.listing, self.guest, -100, -90, BookingStatus.CONFIRMED)  # too old
        self.assertEqual(self.post(self.guest).status_code, 201)  # reviews the recent stay from setUp
        self.assertEqual(self.post(self.guest).status_code, 409)  # the recent one is done, the old one expired

    def test_no_completed_stay_is_still_403(self):
        self.assertEqual(self.post(self.stranger).status_code, 403)

    def test_same_author_can_review_different_listings(self):
        other = make_listing(self.landlord, title='Another one')
        make_booking(other, self.guest, -10, -7, BookingStatus.CONFIRMED)
        self.assertEqual(self.post(self.guest).status_code, 201)
        self.assertEqual(self.post(self.guest, listing=other).status_code, 201)

    def test_database_enforces_uniqueness_and_rating_range(self):
        Review.objects.create(booking=self.stay, rating=4, comment='ok')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Review.objects.create(booking=self.stay, rating=3, comment='dup')   # a second one for the same booking
        other_stay = make_booking(self.listing, self.guest2, -20, -17, BookingStatus.CONFIRMED)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Review.objects.create(booking=other_stay, rating=9, comment='bad rating')

    def test_validation(self):
        bad = {
            'rating 0': {'rating': 0, 'comment': 'fine text'},
            'rating 6': {'rating': 6, 'comment': 'fine text'},
            'rating text': {'rating': 'abc', 'comment': 'fine text'},
            'rating float': {'rating': 4.5, 'comment': 'fine text'},
            'empty comment': {'rating': 4, 'comment': ''},
            'blank comment': {'rating': 4, 'comment': '   '},
            'missing rating': {'comment': 'fine text'},
            'missing comment': {'rating': 4},
            'comment too long': {'rating': 4, 'comment': 'x' * 2001},
        }
        for label, body in bad.items():
            with self.subTest(label):
                self.assertEqual(self.post(self.guest, body).status_code, 400)
        self.assertEqual(Review.objects.count(), 0)

    def test_rating_boundaries_are_accepted(self):
        make_booking(self.listing, self.guest2, -20, -17, BookingStatus.CONFIRMED)
        for rating, user in ((1, self.guest), (5, self.guest2)):
            with self.subTest(rating=rating):
                self.assertEqual(self.post(user, {'rating': rating, 'comment': 'boundary'}).status_code, 201)

    def test_unknown_and_hidden_listing(self):
        unknown = f'{API}listings/019a0000-0000-7000-8000-000000000000/reviews/'
        self.assertEqual(client_for(self.guest).post(unknown, GOOD, format='json').status_code, 404)
        self.listing.is_active = False
        self.listing.save()
        self.assertEqual(self.post(self.guest).status_code, 404)


class ReviewListTests(ReviewTestBase):
    def test_public_read_without_token(self):
        response = APIClient().get(reviews_url(self.listing))
        self.assertEqual((response.status_code, response.json()['count']), (200, 0))

    def test_list_shows_reviews_newest_first_with_author_name(self):
        make_review(self.listing, self.guest, 5, 'first')
        make_review(self.listing, self.guest2, 2, 'second')
        results = APIClient().get(reviews_url(self.listing)).json()['results']
        self.assertEqual([x['comment'] for x in results], ['second', 'first'])
        self.assertEqual(results[0]['author']['first_name'], 'Test')
        self.assertNotIn('email', results[0]['author'])

    def test_only_reviews_of_this_listing(self):
        other = make_listing(self.landlord, title='Another one')
        make_review(other, self.guest, 1, 'elsewhere')
        self.assertEqual(APIClient().get(reviews_url(self.listing)).json()['count'], 0)
        self.assertEqual(APIClient().get(reviews_url(other)).json()['count'], 1)

    def test_pagination(self):
        for i in range(3):
            make_review(self.listing, make_user(f'u{i}@example.com'), 3, f'c{i}')
        data = APIClient().get(reviews_url(self.listing) + '?page_size=2').json()
        self.assertEqual((data['count'], len(data['results']), bool(data['next'])), (3, 2, True))

    def test_unknown_listing_is_404(self):
        self.assertEqual(APIClient().get(f'{API}listings/019a0000-0000-7000-8000-000000000000/reviews/').status_code, 404)

    def test_hidden_listing_reviews_visible_only_to_owner(self):
        self.listing.is_active = False
        self.listing.save()
        self.assertEqual(APIClient().get(reviews_url(self.listing)).status_code, 404)
        self.assertEqual(client_for(self.guest).get(reviews_url(self.listing)).status_code, 404)
        self.assertEqual(client_for(self.landlord).get(reviews_url(self.listing)).status_code, 200)


class RatingOnListingTests(ReviewTestBase):
    def listing_body(self):
        return APIClient().get(f'{API}listings/{self.listing.pk}/').json()

    def test_rating_is_null_until_first_review(self):
        body = self.listing_body()
        self.assertEqual((body['reviews_count'], body['avg_rating']), (0, None))

    def test_rating_updates_after_each_review(self):
        self.post(self.guest, {'rating': 5, 'comment': 'great'})
        body = self.listing_body()
        self.assertEqual((body['reviews_count'], body['avg_rating']), (1, 5.0))
        make_booking(self.listing, self.guest2, -20, -17, BookingStatus.CONFIRMED)
        self.post(self.guest2, {'rating': 2, 'comment': 'noisy'})
        body = self.listing_body()
        self.assertEqual((body['reviews_count'], body['avg_rating']), (2, 3.5))

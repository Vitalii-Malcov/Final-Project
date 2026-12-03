from rest_framework import serializers

from apps.listings.serializers import OwnerSerializer
from apps.reviews.models import Review


class ReviewSerializer(serializers.ModelSerializer):
    """Reading a review. The author is id and name, without email and phone (reviews are public)."""

    # The listing and author fields do not exist in the table: we take them from the booking the review is tied to.
    # The API response format has not changed because of this.
    listing = serializers.UUIDField(source='booking.listing_id', read_only=True, help_text='ID of the reviewed listing.')
    author = OwnerSerializer(source='booking.tenant', read_only=True, help_text='The tenant who wrote the review.')

    class Meta:
        model = Review
        fields = ('id', 'listing', 'author', 'rating', 'comment', 'created_at', 'updated_at')
        read_only_fields = fields
        extra_kwargs = {
            'id': {'help_text': 'Review ID (UUID).'},
            'rating': {'help_text': 'Rating from 1 (worst) to 5 (best).'},
            'comment': {'help_text': 'Review text.'},
            'created_at': {'help_text': 'Creation time.'},
            'updated_at': {'help_text': 'Last change time.'},
        }


class ReviewCreateSerializer(serializers.ModelSerializer):
    """Creating a review: only rating and text.

    The client sends only the rating and the text. The view finds the booking by the listing from the URL and
    the user from the token; the review's author and listing are taken from this booking. Accepting
    them from the body is not allowed: otherwise a review could be written "in someone else's name" or about someone else's home.
    The rating range 1..5 comes from the model validators.
    """

    class Meta:
        model = Review
        fields = ('rating', 'comment')
        extra_kwargs = {
            'rating': {'help_text': 'Rating from 1 (worst) to 5 (best).'},
            'comment': {'max_length': 2000, 'help_text': 'Review text, max. 2000 characters.'},
        }

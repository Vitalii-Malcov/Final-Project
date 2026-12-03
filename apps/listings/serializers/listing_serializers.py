from rest_framework import serializers

from apps.listings.models import Listing
from apps.users.models import User


class OwnerSerializer(serializers.ModelSerializer):
    """Short landlord data inside a listing.

    Email and phone are intentionally not returned: listings are read by everyone, including anonymous users,
    and contacts are personal data.
    """

    class Meta:
        model = User
        fields = ('id', 'first_name', 'last_name')
        read_only_fields = fields
        extra_kwargs = {
            'id': {'help_text': 'User ID (UUID).'},
            'first_name': {'help_text': 'First name.'},
            'last_name': {'help_text': 'Last name.'},
        }


class ListingSerializer(serializers.ModelSerializer):
    """Reading: what the client sees in the list and on the listing card.

    views_count / reviews_count / avg_rating are annotations from
    Listing.objects.with_stats(), the table itself has no such columns. So
    the queryset in the view must have .with_stats(), otherwise the fields disappear from the response.
    """

    owner = OwnerSerializer(read_only=True, help_text='The landlord who published the listing.')
    views_count = serializers.IntegerField(read_only=True, help_text='Number of different users who viewed the listing.')
    reviews_count = serializers.IntegerField(read_only=True, help_text='Number of reviews.')
    avg_rating = serializers.FloatField(
        read_only=True, allow_null=True,  # null while there are no reviews
        help_text='Average rating from 1 to 5, or null if there are no reviews yet.',
    )

    class Meta:
        model = Listing
        fields = (
            'id', 'owner', 'title', 'description', 'city', 'district', 'address',
            'price', 'rooms', 'housing_type', 'is_active',
            'views_count', 'reviews_count', 'avg_rating',
            'created_at', 'updated_at',
        )
        read_only_fields = fields
        extra_kwargs = {
            'id': {'help_text': 'Listing ID (UUID).'},
            'title': {'help_text': 'Short title.'},
            'description': {'help_text': 'Full description.'},
            'city': {'help_text': 'City.'},
            'district': {'help_text': 'District (may be empty).'},
            'address': {'help_text': 'Street address.'},
            'price': {'help_text': 'Price per night.'},
            'rooms': {'help_text': 'Number of rooms.'},
            'housing_type': {'help_text': 'Type of housing.'},
            'is_active': {'help_text': 'Whether the listing is visible to everyone. Inactive listings are visible only to the owner.'},
            'created_at': {'help_text': 'Creation time.'},
            'updated_at': {'help_text': 'Last change time.'},
        }


class ListingWriteSerializer(serializers.ModelSerializer):
    """Writing: creation (POST) and change (PUT/PATCH).

    A class separate from ListingSerializer because the set of fields differs: for writing
    owner, the statistics counters and dates must not be accepted. The rules (title >= 5 characters,
    description >= 20, price >= 1, rooms 1..50) live in the validators of the MODEL, and
    ModelSerializer picks them up automatically. This way a rule is written once and
    works both in the API and in the admin.
    """

    class Meta:
        model = Listing
        fields = (
            'title', 'description', 'city', 'district', 'address',
            'price', 'rooms', 'housing_type', 'is_active',
        )
        # district in the model has blank=True, so ModelSerializer makes it optional by itself.
        extra_kwargs = {
            'title': {'help_text': 'Short title, at least 5 characters.'},
            'description': {'help_text': 'Full description, at least 20 characters.'},
            'city': {'help_text': 'City.'},
            'district': {'help_text': 'District (optional).'},
            'address': {'help_text': 'Street address.'},
            'price': {'help_text': 'Price per night, at least 1.'},
            'rooms': {'help_text': 'Number of rooms, from 1 to 50.'},
            'housing_type': {'help_text': 'Type of housing.'},
            'is_active': {'help_text': 'Whether the listing is visible to everyone.'},
        }

    # owner is never accepted here: the view sets it from the token
    # (serializer.save(owner=request.user)). Otherwise a landlord could create
    # a listing "on behalf of" another user by passing someone else's owner in the body.


class ListingToggleStatusSerializer(serializers.Serializer):
    """PATCH listings/<id>/toggle-status/: the body is optional.

    Without a body — switch to the opposite. With {"is_active": false} — set explicitly.
    An explicit value is useful when the request was repeated (the network blinked): repeating "turn off"
    will not turn the listing back on, while repeating "toggle" would.
    """

    is_active = serializers.BooleanField(
        required=False, help_text='Target value. If omitted, the current value is inverted.',
    )

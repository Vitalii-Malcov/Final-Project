from django.db.models import F
from rest_framework import serializers

from apps.listings.choices.housing_types import HousingType
from apps.listings.models import SearchQuery

# What the user writes in ?ordering= -> which field (annotation) we sort by.
# The list is closed (a whitelist): an arbitrary field name from the client must not be put into order_by().
# A minus before the name = descending, as in Django.
ORDERING_FIELDS = {
    'price': 'price',
    'created_at': 'created_at',
    'views': 'views_count',      # annotation from with_stats()
    'reviews': 'reviews_count',  # annotation from with_stats()
    'rating': 'avg_rating',      # annotation from with_stats()
}
ORDERING_CHOICES = list(ORDERING_FIELDS) + [f'-{name}' for name in ORDERING_FIELDS]
DEFAULT_ORDERING = '-created_at'  # new listings first


class ListingFilterSerializer(serializers.Serializer):
    """Validation of the query parameters of GET /listings/.

    Usage in the view:
        f = ListingFilterSerializer(data=request.query_params)
        f.is_valid(raise_exception=True)   # any error -> 400 with a description
        params = f.validated_data

    Why a separate serializer and not request.query_params.get(...) directly in the view:
    all parameters arrive as strings, and without validation ?price_min=abc would give a 500
    (ValueError) or silently filter by garbage. Here the type, the range and
    the allowed values are checked in one place, and the client gets a 400 with
    a clear text.
    """

    # allow_blank=True: "?search=" (an empty string) is treated as "parameter not set".
    search = serializers.CharField(required=False, allow_blank=True, max_length=100)
    price_min = serializers.DecimalField(required=False, max_digits=10, decimal_places=2, min_value=0)
    price_max = serializers.DecimalField(required=False, max_digits=10, decimal_places=2, min_value=0)
    city = serializers.CharField(required=False, allow_blank=True, max_length=100)
    district = serializers.CharField(required=False, allow_blank=True, max_length=100)
    rooms_min = serializers.IntegerField(required=False, min_value=1, max_value=50)
    rooms_max = serializers.IntegerField(required=False, min_value=1, max_value=50)
    # Arrives as the string "apartment,house", turned into a list in validate_housing_type.
    housing_type = serializers.CharField(required=False, allow_blank=True)
    ordering = serializers.ChoiceField(required=False, choices=ORDERING_CHOICES, default=DEFAULT_ORDERING)

    def validate_housing_type(self, value):
        # Split by comma, clean whitespace and case, remove duplicates (keeping the order).
        requested = list(dict.fromkeys(
            part.strip().lower() for part in value.split(',') if part.strip()
        ))
        invalid = [item for item in requested if item not in HousingType.values]
        if invalid:
            raise serializers.ValidationError(
                f'Invalid housing type(s): {", ".join(invalid)}. '
                f'Allowed: {", ".join(HousingType.values)}.'
            )
        return requested  # list of allowed values, may be empty

    def validate(self, attrs):
        # Cross-field checks: a range cannot be "reversed".
        errors = {}
        if 'price_min' in attrs and 'price_max' in attrs and attrs['price_min'] > attrs['price_max']:
            errors['price_min'] = 'price_min must not be greater than price_max.'
        if 'rooms_min' in attrs and 'rooms_max' in attrs and attrs['rooms_min'] > attrs['rooms_max']:
            errors['rooms_min'] = 'rooms_min must not be greater than rooms_max.'
        if errors:
            raise serializers.ValidationError(errors)

        # Prepare the arguments for order_by(): the chosen field + '-id' as a fallback key.
        # Without it, with equal values (many listings at one price) MySQL is free to
        # return them in any order, and on neighbouring pagination pages records
        # would repeat or get lost. Our id is a UUIDv7, it grows with time, so
        # '-id' gives a stable "newest first" order.
        ordering = attrs.get('ordering', DEFAULT_ORDERING)
        field = ORDERING_FIELDS[ordering.lstrip('-')]
        descending = ordering.startswith('-')
        if field == 'avg_rating':
            # For listings without reviews avg_rating = NULL. What MySQL does with NULL by default:
            # with ASC it puts them FIRST, with DESC LAST, and for the user "the best
            # by rating" would suddenly start with the unrated ones. nulls_last=True puts
            # the unrated at the end in BOTH directions. MySQL cannot do NULLS LAST itself,
            # Django emulates it (ORDER BY (col IS NULL), col).
            primary = F(field).desc(nulls_last=True) if descending else F(field).asc(nulls_last=True)
        else:
            primary = f'-{field}' if descending else field
        attrs['order_by'] = (primary, '-id')
        return attrs


class SearchQuerySerializer(serializers.ModelSerializer):
    """An item of the user's search history (GET listings/searches/my/)."""

    class Meta:
        model = SearchQuery
        fields = ('id', 'keyword', 'city', 'district', 'price_min', 'price_max', 'rooms_min', 'rooms_max',
                  'housing_type', 'created_at')
        read_only_fields = fields
        extra_kwargs = {
            'id': {'help_text': 'Entry ID.'},
            'keyword': {'help_text': 'Normalized search keywords (lower case); empty if only filters were used.'},
            'city': {'help_text': 'City filter, normalized (lower case). Null if not used.'},
            'district': {'help_text': 'District filter, normalized (lower case). Null if not used.'},
            'price_min': {'help_text': 'Minimum price filter. Null if not used.'},
            'price_max': {'help_text': 'Maximum price filter. Null if not used.'},
            'rooms_min': {'help_text': 'Minimum rooms filter. Null if not used.'},
            'rooms_max': {'help_text': 'Maximum rooms filter. Null if not used.'},
            'housing_type': {'help_text': 'Housing type filter, comma separated (e.g. "apartment,house"). Null if not used.'},
            'created_at': {'help_text': 'When the search was made.'},
        }


class PopularSearchSerializer(serializers.Serializer):
    """An item of the "popular queries": the word and how many times it was searched.

    This is not a model but the result of GROUP BY keyword + COUNT(*), so a plain Serializer.
    """

    keyword = serializers.CharField(help_text='Normalized search keywords.')
    count = serializers.IntegerField(help_text='Number of different users who searched for it.')


class PopularLimitSerializer(serializers.Serializer):
    """Validation of ?limit= for GET listings/searches/popular/ (default 10, maximum 100)."""

    limit = serializers.IntegerField(required=False, min_value=1, max_value=100, default=10)

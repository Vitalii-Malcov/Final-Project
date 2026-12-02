import django.db.models.functions.text
import django.db.models.lookups
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("listings", "0002_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="listing",
            constraint=models.CheckConstraint(
                condition=models.Q(("price__gte", 1)), name="listing_price_gte_1"
            ),
        ),
        migrations.AddConstraint(
            model_name="listing",
            constraint=models.CheckConstraint(
                condition=models.Q(("rooms__gte", 1), ("rooms__lte", 50)),
                name="listing_rooms_1_50",
            ),
        ),
        migrations.AddConstraint(
            model_name="listing",
            constraint=models.CheckConstraint(
                condition=django.db.models.lookups.GreaterThanOrEqual(
                    django.db.models.functions.text.Length("title"), 5
                ),
                name="listing_title_min_5",
            ),
        ),
        migrations.AddConstraint(
            model_name="listing",
            constraint=models.CheckConstraint(
                condition=django.db.models.lookups.GreaterThanOrEqual(
                    django.db.models.functions.text.Length("description"), 20
                ),
                name="listing_description_min_20",
            ),
        ),
        migrations.AddConstraint(
            model_name="listing",
            constraint=models.CheckConstraint(
                condition=models.Q(("city", ""), _negated=True),
                name="listing_city_not_empty",
            ),
        ),
        migrations.AddConstraint(
            model_name="listing",
            constraint=models.CheckConstraint(
                condition=models.Q(("address", ""), _negated=True),
                name="listing_address_not_empty",
            ),
        ),
        migrations.AddConstraint(
            model_name="listing",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "housing_type__in",
                        ["apartment", "house", "studio", "room", "townhouse"],
                    )
                ),
                name="listing_housing_type_valid",
            ),
        ),
        migrations.AddConstraint(
            model_name="searchquery",
            constraint=models.CheckConstraint(
                condition=models.Q(("keyword", ""), _negated=True),
                name="search_keyword_not_empty",
            ),
        ),
    ]

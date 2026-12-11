from django.db import migrations, models
from django.db.models import Q


def total_to_per_night(apps, schema_editor):
    # Old bookings hold the total for the whole period. Price per night = total / number of nights.
    # The division returns the original price per night ONLY if the total was calculated by this application
    # as price x nights; for totals entered in another way the result may be inexact.
    # (The code of the applied migration is not changed, only the comment was fixed.)
    Booking = apps.get_model('bookings', 'Booking')
    for booking in Booking.objects.all():
        nights = (booking.end_date - booking.start_date).days
        booking.price_per_night = booking.price_per_night / nights
        booking.save(update_fields=['price_per_night'])


def per_night_to_total(apps, schema_editor):
    # Reverse step (migrate bookings 0005): back to the total for the whole period.
    Booking = apps.get_model('bookings', 'Booking')
    for booking in Booking.objects.all():
        nights = (booking.end_date - booking.start_date).days
        booking.price_per_night = booking.price_per_night * nights
        booking.save(update_fields=['price_per_night'])


class Migration(migrations.Migration):
    """total_price (computed value) -> price_per_night (source data)."""

    dependencies = [
        ('bookings', '0005_protect_booking_history'),
    ]

    operations = [
        # The old constraint references total_price, so it is dropped before the rename.
        migrations.RemoveConstraint(model_name='booking', name='booking_total_price_positive'),
        # RenameField keeps the column data (ALTER TABLE ... RENAME COLUMN).
        migrations.RenameField(model_name='booking', old_name='total_price', new_name='price_per_night'),
        migrations.RunPython(total_to_per_night, per_night_to_total),
        migrations.AlterField(
            model_name='booking', name='price_per_night',
            field=models.DecimalField(max_digits=10, decimal_places=2),
        ),
        migrations.AddConstraint(
            model_name='booking',
            constraint=models.CheckConstraint(
                condition=Q(price_per_night__gte=1), name='booking_price_per_night_gte_1',
            ),
        ),
    ]

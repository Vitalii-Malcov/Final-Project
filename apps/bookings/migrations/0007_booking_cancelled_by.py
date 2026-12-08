from django.db import migrations, models
from django.db.models import Q


def set_existing_cancelled_by_tenant(apps, schema_editor):
    # Before this migration only the tenant could cancel, so every cancelled booking was theirs.
    Booking = apps.get_model('bookings', 'Booking')
    Booking.objects.filter(status='cancelled').update(cancelled_by='tenant')


class Migration(migrations.Migration):

    dependencies = [
        ('bookings', '0006_price_per_night'),
    ]

    operations = [
        migrations.AddField(
            model_name='booking',
            name='cancelled_by',
            field=models.CharField(
                blank=True, choices=[('tenant', 'Tenant'), ('landlord', 'Landlord')], max_length=8, null=True),
        ),
        # Reverse is a no-op: dropping the column in the AddField reverse removes the data anyway.
        migrations.RunPython(set_existing_cancelled_by_tenant, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='booking',
            constraint=models.CheckConstraint(
                condition=Q(cancelled_by__isnull=True) | Q(cancelled_by__in=['tenant', 'landlord']),
                name='booking_cancelled_by_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='booking',
            constraint=models.CheckConstraint(
                condition=(Q(status='cancelled', cancelled_by__isnull=False)
                           | (~Q(status='cancelled') & Q(cancelled_by__isnull=True))),
                name='booking_cancelled_by_consistent',
            ),
        ),
    ]

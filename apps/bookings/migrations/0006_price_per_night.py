from django.db import migrations, models
from django.db.models import Q


def total_to_per_night(apps, schema_editor):
    # В старых бронях лежит сумма за весь период. Цена за ночь = сумма / число ночей
    # (делится нацело: сумма и считалась как price x nights).
    Booking = apps.get_model('bookings', 'Booking')
    for booking in Booking.objects.all():
        nights = (booking.end_date - booking.start_date).days
        booking.price_per_night = booking.price_per_night / nights
        booking.save(update_fields=['price_per_night'])


def per_night_to_total(apps, schema_editor):
    # Обратный переход (migrate bookings 0005): снова сумма за весь период.
    Booking = apps.get_model('bookings', 'Booking')
    for booking in Booking.objects.all():
        nights = (booking.end_date - booking.start_date).days
        booking.price_per_night = booking.price_per_night * nights
        booking.save(update_fields=['price_per_night'])


class Migration(migrations.Migration):
    """total_price (вычисляемое значение) -> price_per_night (исходные данные)."""

    dependencies = [
        ('bookings', '0005_protect_booking_history'),
    ]

    operations = [
        # Старое ограничение ссылается на total_price — снимаем его до переименования.
        migrations.RemoveConstraint(model_name='booking', name='booking_total_price_positive'),
        # RenameField сохраняет данные колонки (ALTER TABLE ... RENAME COLUMN).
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

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def link_bookings(apps, schema_editor):
    """For every old review without a booking we find a confirmed booking of this author
    on this listing that does not have a review yet."""
    Review = apps.get_model('reviews', 'Review')
    Booking = apps.get_model('bookings', 'Booking')
    orphans = []
    for review in Review.objects.filter(booking__isnull=True):
        booking = (
            Booking.objects.filter(
                listing_id=review.listing_id, tenant_id=review.author_id,
                status='confirmed', review__isnull=True,
            )
            .order_by('-end_date')
            .first()
        )
        if booking is None:
            orphans.append(str(review.pk))
        else:
            review.booking = booking
            review.save(update_fields=['booking'])
    if orphans:
        # We do not delete data silently: a review without a stay has to be sorted out manually.
        raise RuntimeError(f'Reviews without a completed booking, fix them manually: {", ".join(orphans)}')


def restore_listing_author(apps, schema_editor):
    """Rollback: fill listing and author from the booking again."""
    Review = apps.get_model('reviews', 'Review')
    for review in Review.objects.select_related('booking'):
        review.listing_id = review.booking.listing_id
        review.author_id = review.booking.tenant_id
        review.save(update_fields=['listing', 'author'])


class Migration(migrations.Migration):
    """Review: listing + author + optional booking -> only a required booking.

    The author and the listing are taken from the booking (booking.tenant, booking.listing), so
    the duplicate fields are removed. The order of operations is chosen so that the migration can
    also be rolled back: before a field is removed, it is made optional.
    """

    dependencies = [
        ('bookings', '0006_price_per_night'),
        ('listings', '0003_add_check_constraints'),
        ('reviews', '0003_add_check_constraints'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # The uniqueness "one review per listing from an author" is replaced by UNIQUE on booking (OneToOne).
        migrations.RemoveConstraint(model_name='review', name='unique_review_per_listing_author'),
        migrations.AlterField(
            model_name='review', name='listing',
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name='reviews', to='listings.listing',
            ),
        ),
        migrations.AlterField(
            model_name='review', name='author',
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name='reviews', to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.RunPython(link_bookings, restore_listing_author),
        migrations.RemoveField(model_name='review', name='listing'),
        migrations.RemoveField(model_name='review', name='author'),
        migrations.AlterField(
            model_name='review', name='booking',
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='review', to='bookings.booking',
            ),
        ),
    ]

from django.db import models


class BookingStatus(models.TextChoices):
    PENDING = 'pending', 'Pending confirmation'
    CONFIRMED = 'confirmed', 'Confirmed'
    REJECTED = 'rejected', 'Rejected by the landlord'
    CANCELLED = 'cancelled', 'Cancelled'


class CancelledBy(models.TextChoices):
    TENANT = 'tenant', 'Tenant'
    LANDLORD = 'landlord', 'Landlord'

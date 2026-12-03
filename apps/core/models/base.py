import uuid

from django.db import models


class UUIDv7Model(models.Model):
    """Abstract model: the primary key is a UUID version 7.

    Why UUID and not 1, 2, 3...:
      * other people's records cannot be enumerated by URL (/bookings/1/, /bookings/2/...);
      * the id can be generated before writing to the DB.
    Why v7 and not v4: v7 starts with a timestamp, so new
    keys grow in ascending order. In InnoDB (MySQL) the primary key is also
    the row storage order, and random v4 values scatter the inserts across the whole
    index, while v7 values are appended to the end. uuid.uuid7 appeared in Python 3.14.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)

    class Meta:
        abstract = True  # no table of its own: the fields are copied into the subclasses


class TimeStampedModel(models.Model):
    """Abstract model: when the record was created and when it was last changed."""

    created_at = models.DateTimeField(auto_now_add=True)  # set once on creation
    updated_at = models.DateTimeField(auto_now=True)      # updated on every save()

    class Meta:
        abstract = True

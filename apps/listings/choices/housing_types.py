from django.db import models


class HousingType(models.TextChoices):
    APARTMENT = 'apartment', 'Apartment'
    HOUSE = 'house', 'House'
    STUDIO = 'studio', 'Studio'
    ROOM = 'room', 'Room'
    TOWNHOUSE = 'townhouse', 'Townhouse'

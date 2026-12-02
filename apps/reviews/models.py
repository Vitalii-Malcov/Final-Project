from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual

from apps.core.models import TimeStampedModel, UUIDv7Model


class Review(UUIDv7Model, TimeStampedModel):
    """Отзыв и оценка арендатора о проживании.

    Отзыв привязан к БРОНИ, а не к паре «объявление + автор». В брони уже есть и
    объявление (booking.listing), и тот, кто жил (booking.tenant). Отдельные поля
    listing и author дублировали бы эти данные, и БД позволила бы им разойтись:
    отзыв «от имени» человека, который в этой брони не жил, или на другое жильё.
    Теперь автор отзыва — всегда арендатор брони, по-другому записать нельзя.
    """

    # OneToOne: одна бронь (одно проживание) = максимум один отзыв, это держит
    # UNIQUE-индекс в БД. PROTECT: пока у брони есть отзыв, бронь не удалить;
    # а брони, в свою очередь, защищены от удаления объявления и пользователя,
    # так что отзывы не пропадут каскадом ни при каком удалении.
    booking = models.OneToOneField('bookings.Booking', on_delete=models.PROTECT, related_name='review')
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField(validators=[MaxLengthValidator(2000)])

    class Meta:
        db_table = 'reviews'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(condition=Q(rating__gte=1, rating__lte=5), name='review_rating_1_5'),
            # Текст отзыва обязателен (в модели нет blank=True) — держим это правило и в БД.
            models.CheckConstraint(condition=~Q(comment=''), name='review_comment_not_empty'),
            # Предел длины текста отзыва (тот же, что в сериализаторе).
            models.CheckConstraint(
                condition=LessThanOrEqual(Length('comment'), 2000), name='review_comment_max_2000',
            ),
        ]

    def __str__(self):
        return f'{self.booking_id}: {self.rating}/5'

    # Автор и объявление не хранятся, а берутся из брони — единственный источник правды.
    @property
    def author(self):
        return self.booking.tenant

    @property
    def listing(self):
        return self.booking.listing

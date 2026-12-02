from decimal import Decimal

from django.apps import apps
from django.conf import settings
from django.core.validators import (
    MaxLengthValidator,
    MaxValueValidator,
    MinLengthValidator,
    MinValueValidator,
)
from django.db import models
from django.db.models import Avg, Count, FloatField, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce, Length
from django.db.models.lookups import GreaterThanOrEqual, LessThanOrEqual

from apps.core.models import TimeStampedModel, UUIDv7Model
from apps.listings.choices.housing_types import HousingType


class ListingQuerySet(models.QuerySet):
    """Переиспользуемые «куски» запросов: Listing.objects.active().with_stats()."""

    def active(self):
        """Только видимые объявления (is_active=True)."""
        return self.filter(is_active=True)

    def with_stats(self):
        """Добавляет к каждому объявлению views_count, reviews_count, avg_rating.

        Почему Subquery, а не annotate(Count('views'), Count('reviews')):
        если одним запросом соединить (JOIN) и просмотры, и отзывы, строки
        перемножаются: 5 просмотров x 3 отзыва = 15 строк, и оба Count()
        вернут завышенные числа (приходится городить distinct=True, это
        медленно). Подзапросы считают каждую таблицу независимо, ничего
        не умножается, и сортировка по этим полям работает как обычная.

        Coalesce подставляет 0 в views_count и reviews_count: «ноль просмотров» и «ноль
        отзывов» — настоящие числа. А avg_rating без отзывов остаётся NULL: средней
        оценки нет, и выдумывать 0.0 нельзя (см. сортировку в search_serializers.py).

        Модели берём через apps.get_model в момент вызова: если импортировать
        Review на уровне модуля, listings и reviews импортируют друг друга
        и получается циклический импорт.
        """
        ListingView = apps.get_model('listings', 'ListingView')
        Review = apps.get_model('reviews', 'Review')

        views = (
            ListingView.objects.filter(listing=OuterRef('pk'))
            .order_by()                 # сбрасываем ordering модели, иначе он попадёт в GROUP BY
            .values('listing')          # группировка по объявлению
            # Каждый просмотр хранится как история; популярность считает разных людей,
            # поэтому повторные просмотры одного человека её не накручивают.
            .annotate(c=Count('user', distinct=True))
            .values('c')
        )
        # У отзыва нет своего поля listing: объявление берётся из брони (booking__listing).
        reviews = (
            Review.objects.filter(booking__listing=OuterRef('pk'))
            .order_by()
            .values('booking__listing')
            .annotate(c=Count('pk'))
            .values('c')
        )
        rating = (
            Review.objects.filter(booking__listing=OuterRef('pk'))
            .order_by()
            .values('booking__listing')
            .annotate(a=Avg('rating'))
            .values('a')
        )
        return self.annotate(
            views_count=Coalesce(Subquery(views, output_field=IntegerField()), 0),
            reviews_count=Coalesce(Subquery(reviews, output_field=IntegerField()), 0),
            # Без Coalesce: у объявления без отзывов средней оценки нет, и это NULL (в JSON null),
            # а не 0.0. Ноль выглядел бы как реальная оценка «ноль звёзд», хотя шкала 1-5.
            avg_rating=Subquery(rating, output_field=FloatField()),
        )


class Listing(UUIDv7Model, TimeStampedModel):
    """Объявление о сдаче жилья."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        # Нет арендодателя -> нет его объявлений. Но если по объявлению есть брони,
        # CASCADE упрётся в PROTECT у Booking.listing, и удаление пользователя отменится.
        on_delete=models.CASCADE,
        related_name='listings',
    )
    title = models.CharField(max_length=200, validators=[MinLengthValidator(5)])
    description = models.TextField(validators=[MinLengthValidator(20), MaxLengthValidator(5000)])
    city = models.CharField(max_length=100, db_index=True)  # по городу фильтруют чаще всего
    district = models.CharField(max_length=100, blank=True)
    address = models.CharField(max_length=255)
    # Деньги — DecimalField, не FloatField: float хранит 0.1 приблизительно
    # (0.1 + 0.2 = 0.30000000000000004), а в счетах копейки должны сходиться точно.
    price = models.DecimalField(
        max_digits=10, decimal_places=2,
        validators=[MinValueValidator(Decimal('1'))],
        help_text='Цена за ночь',
    )
    rooms = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(50)])
    housing_type = models.CharField(max_length=16, choices=HousingType.choices)
    is_active = models.BooleanField(default=True)

    objects = ListingQuerySet.as_manager()

    class Meta:
        db_table = 'listings'
        ordering = ['-created_at']
        indexes = [
            # Составные индексы под реальные запросы: «активные, отсортированные/
            # отфильтрованные по цене (или комнатам)». is_active стоит первым, потому
            # что по нему фильтруют всегда.
            models.Index(fields=['is_active', 'price']),
            models.Index(fields=['is_active', 'rooms']),
            models.Index(fields=['housing_type']),
        ]
        # Валидаторы полей (MinValueValidator и т.п.) работают только в Python: в сериализаторе,
        # админке, full_clean(). Прямой INSERT в MySQL или Listing.objects.create() их обходит.
        # Поэтому те же правила дублируем в самой БД как CHECK-ограничения (MySQL 8.0.16+
        # их соблюдает): некорректную строку не сохранит никто — ни API, ни скрипт, ни SQL-консоль.
        constraints = [
            models.CheckConstraint(condition=Q(price__gte=1), name='listing_price_gte_1'),
            models.CheckConstraint(condition=Q(rooms__gte=1, rooms__lte=50), name='listing_rooms_1_50'),
            # Длина строки: CHAR_LENGTH(title) >= 5 (Length считает символы, а не байты).
            models.CheckConstraint(condition=GreaterThanOrEqual(Length('title'), 5), name='listing_title_min_5'),
            models.CheckConstraint(
                condition=GreaterThanOrEqual(Length('description'), 20), name='listing_description_min_20',
            ),
            # Верхний предел: без него в описание можно сложить десятки килобайт текста.
            models.CheckConstraint(
                condition=LessThanOrEqual(Length('description'), 5000), name='listing_description_max_5000',
            ),
            models.CheckConstraint(condition=~Q(city=''), name='listing_city_not_empty'),
            models.CheckConstraint(condition=~Q(address=''), name='listing_address_not_empty'),
            # choices тоже проверяются только в Python: без CHECK в колонку можно записать 'castle'.
            models.CheckConstraint(
                condition=Q(housing_type__in=HousingType.values), name='listing_housing_type_valid',
            ),
        ]

    def __str__(self):
        return f'{self.title} ({self.city})'

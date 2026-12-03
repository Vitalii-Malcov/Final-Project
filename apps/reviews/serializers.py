from rest_framework import serializers

from apps.listings.serializers import OwnerSerializer
from apps.reviews.models import Review


class ReviewSerializer(serializers.ModelSerializer):
    """Чтение отзыва. Автор — id и имя, без email и телефона (отзывы публичные)."""

    # Полей listing и author в таблице нет: берём их из брони, к которой привязан отзыв.
    # Формат ответа API от этого не изменился.
    listing = serializers.UUIDField(source='booking.listing_id', read_only=True, help_text='ID of the reviewed listing.')
    author = OwnerSerializer(source='booking.tenant', read_only=True, help_text='The tenant who wrote the review.')

    class Meta:
        model = Review
        fields = ('id', 'listing', 'author', 'rating', 'comment', 'created_at', 'updated_at')
        read_only_fields = fields
        extra_kwargs = {
            'id': {'help_text': 'Review ID (UUID).'},
            'rating': {'help_text': 'Rating from 1 (worst) to 5 (best).'},
            'comment': {'help_text': 'Review text.'},
            'created_at': {'help_text': 'Creation time.'},
            'updated_at': {'help_text': 'Last change time.'},
        }


class ReviewCreateSerializer(serializers.ModelSerializer):
    """Создание отзыва: только оценка и текст.

    Клиент присылает только оценку и текст. Бронь находит view по объявлению из URL и
    пользователю из токена; автор и объявление отзыва берутся из этой брони. Принимать
    их из тела нельзя: иначе можно было бы написать отзыв «от чужого имени» или на чужое жильё.
    Диапазон rating 1..5 берётся из валидаторов модели.
    """

    class Meta:
        model = Review
        fields = ('rating', 'comment')
        extra_kwargs = {
            'rating': {'help_text': 'Rating from 1 (worst) to 5 (best).'},
            'comment': {'max_length': 2000, 'help_text': 'Review text, max. 2000 characters.'},
        }

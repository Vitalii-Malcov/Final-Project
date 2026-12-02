"""Сервис пользователей: пользователей деактивируют, а не удаляют.

Объявления, брони и отзывы деактивированного пользователя остаются: это история сделок
других людей. Пользователя с бронями удалить нельзя и так (on_delete=PROTECT).
"""
from django.db import transaction
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.users.models import User


def deactivate_user(user: User) -> None:
    """Отключает вход и сразу отзывает все выданные refresh-токены пользователя."""
    with transaction.atomic():
        user.is_active = False
        user.save(update_fields=['is_active'])
        # Деактивированный пользователь не может войти и обновить токен, а в чёрный
        # список заносим уже выданные refresh-токены, чтобы доступ пропал сразу.
        for token in OutstandingToken.objects.filter(user=user):
            BlacklistedToken.objects.get_or_create(token=token)


def activate_user(user: User) -> None:
    """Возвращает пользователю возможность входить (старые токены остаются отозванными)."""
    user.is_active = True
    user.save(update_fields=['is_active'])

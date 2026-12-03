from functools import cached_property

from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import (
    GenericAPIView,
    ListAPIView,
    ListCreateAPIView,
    RetrieveUpdateDestroyAPIView,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.core.openapi import (
    ERR_FORBIDDEN,
    ERR_NOT_FOUND,
    ERR_UNAUTHORIZED,
    LISTING_FILTER_PARAMETERS,
    LISTING_ID,
    TAG_LISTINGS,
    ErrorDetailSerializer,
    validation_error,
)
from apps.core.permissions import IsLandlord, IsLandlordOrReadOnly, IsOwnerOrReadOnly
from apps.listings.models import Listing, ListingView, SearchQuery
from apps.listings.serializers import (
    ListingFilterSerializer,
    ListingSerializer,
    ListingToggleStatusSerializer,
    ListingWriteSerializer,
)


def apply_filters(queryset, params):
    """Применяет проверенные параметры (validated_data ListingFilterSerializer) к queryset."""
    # Поиск по ключевым словам: КАЖДОЕ слово должно встретиться в заголовке ИЛИ описании.
    # «berlin balkon» найдёт объявления, где есть оба слова (не обязательно рядом).
    # icontains экранирует % и _ сам, SQL-инъекции здесь нет.
    for word in params.get('search', '').split():
        queryset = queryset.filter(Q(title__icontains=word) | Q(description__icontains=word))

    if 'price_min' in params:
        queryset = queryset.filter(price__gte=params['price_min'])
    if 'price_max' in params:
        queryset = queryset.filter(price__lte=params['price_max'])
    if params.get('city'):
        queryset = queryset.filter(city__iexact=params['city'])  # «berlin» == «Berlin»
    if params.get('district'):
        queryset = queryset.filter(district__iexact=params['district'])
    if 'rooms_min' in params:
        queryset = queryset.filter(rooms__gte=params['rooms_min'])
    if 'rooms_max' in params:
        queryset = queryset.filter(rooms__lte=params['rooms_max'])
    if params.get('housing_type'):  # список, например ['apartment', 'house']
        queryset = queryset.filter(housing_type__in=params['housing_type'])

    return queryset.order_by(*params['order_by'])


def stats_queryset():
    """Базовый queryset: все объявления со статистикой и владельцем одним запросом.

    select_related('owner') делает JOIN, иначе на каждое объявление в списке ушёл бы
    отдельный запрос за владельцем (проблема N+1).
    """
    return Listing.objects.with_stats().select_related('owner')


class ListingObjectMixin:
    """Поиск одного объявления по <uuid:pk> с правилом видимости.

    Неактивное объявление видит только владелец. Всем остальным отвечаем 404, а не 403:
    «запрещено» подтвердило бы, что такое объявление существует.
    """

    def get_queryset(self):
        return stats_queryset()

    def get_object(self):
        obj = get_object_or_404(self.get_queryset(), pk=self.kwargs['pk'])
        if not obj.is_active and obj.owner_id != self.request.user.id:
            raise Http404
        # Права на объект (IsOwnerOrReadOnly) проверяем ПОСЛЕ скрытия: иначе для
        # неактивного чужого объявления вернулось бы 403 вместо 404.
        self.check_object_permissions(self.request, obj)
        return obj


# Optionales Token: ohne Token ist alles öffentlich, mit Token wird z. B. der Suchverlauf einem Nutzer zugeordnet.
OPTIONAL_JWT = [{}, {'jwtAuth': []}]


@extend_schema_view(
    get=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Search and list active listings',
        description=(
            'Public list of **active** listings with filtering, keyword search, sorting and pagination. '
            'No token is needed. All filters are optional and can be combined. Invalid filter values '
            'return 400. A keyword search on the first page is saved to the search history '
            '(and counted for popular searches when a token is sent).'
        ),
        parameters=LISTING_FILTER_PARAMETERS,
        auth=OPTIONAL_JWT,
        responses={200: ListingSerializer, 400: validation_error({'price_min': ['price_min must not be greater than price_max.']})},
    ),
    post=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Create a listing',
        description=(
            'Publishes a new listing. Requires the **landlord** role. The owner is always the user of the '
            'token; it cannot be set in the body. Rules: `title` at least 5 characters, `description` at '
            'least 20, `price` at least 1, `rooms` from 1 to 50.'
        ),
        request=ListingWriteSerializer,
        examples=[OpenApiExample(
            'New apartment',
            value={'title': 'Bright flat near Alexanderplatz', 'description': 'Two bright rooms with a balcony, '
                   'five minutes from the subway.', 'city': 'Berlin', 'district': 'Mitte',
                   'address': 'Karl-Liebknecht-Str. 12', 'price': '85.00', 'rooms': 2,
                   'housing_type': 'apartment', 'is_active': True},
            request_only=True,
        )],
        responses={
            201: ListingSerializer,
            400: validation_error({'title': ['Ensure this field has at least 5 characters.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
        },
    ),
)
class ListingListCreateView(ListCreateAPIView):
    """GET — публичный список с поиском и фильтрами; POST — создание (арендодатель)."""

    # Явно: чтение открыто всем, включая анонимов (иначе сработал бы дефолтный
    # IsAuthenticated и GET без токена вернул бы 401), запись — только landlord.
    permission_classes = [IsLandlordOrReadOnly]
    serializer_class = ListingSerializer

    @cached_property
    def filter_params(self):
        # Любой неверный параметр -> ValidationError -> 400.
        # cached_property: проверяем один раз за запрос, хотя читаем в нескольких местах.
        serializer = ListingFilterSerializer(data=self.request.query_params)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def get_queryset(self):
        return apply_filters(stats_queryset().active(), self.filter_params)

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        self._save_search_history(request)  # только если выше не было ошибки (400/404)
        return response

    def _save_search_history(self, request):
        # Нормализуем: нижний регистр и один пробел между словами, чтобы
        # «Berlin  Balkon» и «berlin balkon» считались одним запросом.
        keyword = ' '.join(self.filter_params.get('search', '').lower().split())
        if not keyword:
            return
        # Листание результатов того же поиска (?page=2...) — не новый поиск.
        if request.query_params.get('page') not in (None, '', '1'):
            return
        SearchQuery.objects.create(
            keyword=keyword,
            user=request.user if request.user.is_authenticated else None,
        )

    def create(self, request, *args, **kwargs):
        serializer = ListingWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # Владелец — из токена. Тело запроса на это поле влиять не может.
        listing = serializer.save(owner=request.user)
        # Отвечаем объектом со статистикой (у только что созданного её ещё нет).
        data = ListingSerializer(stats_queryset().get(pk=listing.pk)).data
        return Response(data, status=status.HTTP_201_CREATED)


@extend_schema_view(
    get=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Get a listing',
        description=(
            'Public listing card. Inactive listings are visible only to their owner; everyone else gets 404. '
            'If a signed-in user (not the owner) opens the card, the view is recorded and counted in '
            '`views_count` (different users are counted once).'
        ),
        parameters=[LISTING_ID],
        auth=OPTIONAL_JWT,
        responses={200: ListingSerializer, 404: ERR_NOT_FOUND},
    ),
    put=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Replace a listing',
        description='Updates all editable fields. Only the **owner** (landlord) can do this.',
        parameters=[LISTING_ID],
        request=ListingWriteSerializer,
        responses={
            200: ListingSerializer,
            400: validation_error({'price': ['Ensure this value is greater than or equal to 1.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
            404: ERR_NOT_FOUND,
        },
    ),
    patch=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Update a listing partially',
        description='Updates only the sent fields. Only the **owner** (landlord) can do this.',
        parameters=[LISTING_ID],
        request=ListingWriteSerializer,
        responses={
            200: ListingSerializer,
            400: validation_error({'rooms': ['Ensure this value is less than or equal to 50.']}),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
            404: ERR_NOT_FOUND,
        },
    ),
    delete=extend_schema(
        tags=[TAG_LISTINGS],
        summary='Delete a listing',
        description=(
            'Deletes a listing that has **no bookings**. A listing with any booking (even a cancelled one) '
            'cannot be deleted because bookings are history; deactivate it with the toggle-status '
            'endpoint instead. Only the **owner** (landlord) can do this.'
        ),
        parameters=[LISTING_ID],
        responses={
            204: OpenApiResponse(description='Deleted. No content.'),
            401: ERR_UNAUTHORIZED,
            403: ERR_FORBIDDEN,
            404: ERR_NOT_FOUND,
            409: OpenApiResponse(
                response=ErrorDetailSerializer,
                description='The listing has bookings and cannot be deleted.',
                examples=[OpenApiExample(
                    'Has bookings',
                    value={'detail': 'Cannot delete a listing with bookings. Deactivate it via toggle-status instead.'},
                    response_only=True)],
            ),
        },
    ),
)
class ListingDetailView(ListingObjectMixin, RetrieveUpdateDestroyAPIView):
    """GET — карточка (публично); PUT/PATCH/DELETE — только владелец."""

    permission_classes = [IsOwnerOrReadOnly]
    serializer_class = ListingSerializer

    def retrieve(self, request, *args, **kwargs):
        listing = self.get_object()
        # Пишем КАЖДЫЙ просмотр авторизованного пользователя, кроме просмотров владельца
        # своего объявления. Анонимные просмотры не записываем.
        user = request.user
        if user.is_authenticated and listing.owner_id != user.id:
            ListingView.objects.create(listing=listing, user=user)
            # Счётчик в ответе считает разных людей: перечитываем, чтобы он учёл этот просмотр.
            listing = stats_queryset().get(pk=listing.pk)
        return Response(ListingSerializer(listing).data)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)  # PATCH -> partial=True, PUT -> False
        listing = self.get_object()
        serializer = ListingWriteSerializer(listing, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(ListingSerializer(stats_queryset().get(pk=listing.pk)).data)

    def destroy(self, request, *args, **kwargs):
        listing = self.get_object()
        # Удалить можно только объявление без броней. Любая бронь (прошлая, текущая,
        # будущая, даже отменённая) — часть истории арендатора и арендодателя, её
        # нельзя стирать вместе с объявлением. Такое объявление снимают с публикации
        # через toggle-status (is_active=False): брони и история сохраняются.
        # Конфликт состояния -> 409. Ту же защиту в БД держит on_delete=PROTECT.
        if listing.bookings.exists():
            return Response(
                {'detail': 'Cannot delete a listing with bookings. Deactivate it via toggle-status instead.'},
                status=status.HTTP_409_CONFLICT,
            )
        listing.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema_view(patch=extend_schema(
    tags=[TAG_LISTINGS],
    summary='Hide or show a listing',
    description=(
        'Switches `is_active`. Without a body the current value is inverted. With `{"is_active": false}` '
        'the value is set explicitly, which makes the call safe to repeat. Hidden listings disappear from '
        'public lists but keep their bookings. Only the **owner** (landlord) can do this.'
    ),
    parameters=[LISTING_ID],
    request=ListingToggleStatusSerializer,
    examples=[OpenApiExample('Hide explicitly', value={'is_active': False}, request_only=True)],
    responses={
        200: ListingSerializer,
        400: validation_error({'is_active': ['Must be a valid boolean.']}),
        401: ERR_UNAUTHORIZED,
        403: ERR_FORBIDDEN,
        404: ERR_NOT_FOUND,
    },
))
class ListingToggleStatusView(ListingObjectMixin, GenericAPIView):
    """PATCH listings/<id>/toggle-status/ — скрыть или снова показать объявление."""

    permission_classes = [IsOwnerOrReadOnly]
    serializer_class = ListingToggleStatusSerializer

    def patch(self, request, pk):
        listing = self.get_object()
        serializer = ListingToggleStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # Явное значение из тела, а если тела нет — противоположное текущему.
        listing.is_active = serializer.validated_data.get('is_active', not listing.is_active)
        # update_fields ускоряет UPDATE, но auto_now срабатывает только для полей из
        # этого списка: без 'updated_at' дата изменения бы не обновилась.
        listing.save(update_fields=['is_active', 'updated_at'])
        return Response(ListingSerializer(listing).data)


@extend_schema_view(get=extend_schema(
    tags=[TAG_LISTINGS],
    summary='List my listings',
    description=(
        'All listings of the current landlord, **including inactive ones**. Supports the same filters, '
        'search, sorting and pagination as the public list. Requires the **landlord** role.'
    ),
    parameters=LISTING_FILTER_PARAMETERS,
    responses={
        200: ListingSerializer,
        400: validation_error({'ordering': ['"foo" is not a valid choice.']}),
        401: ERR_UNAUTHORIZED,
        403: ERR_FORBIDDEN,
    },
))
class MyListingsView(ListAPIView):
    """GET listings/my/ — свои объявления арендодателя, включая неактивные."""

    permission_classes = [IsLandlord]
    serializer_class = ListingSerializer

    def get_queryset(self):
        serializer = ListingFilterSerializer(data=self.request.query_params)
        serializer.is_valid(raise_exception=True)
        queryset = stats_queryset().filter(owner=self.request.user)  # без .active()
        return apply_filters(queryset, serializer.validated_data)


@extend_schema_view(get=extend_schema(
    tags=[TAG_LISTINGS],
    summary='List popular listings',
    description=(
        'Public list of active listings, the most viewed first. Views are counted per different '
        'signed-in user. Paginated.'
    ),
    auth=[],
    responses={200: ListingSerializer},
))
class PopularListingsView(ListAPIView):
    """GET listings/popular/ — активные объявления, самые просматриваемые первыми."""

    permission_classes = [AllowAny]  # публично
    serializer_class = ListingSerializer

    def get_queryset(self):
        # '-id' — запасной ключ для стабильной пагинации при равном числе просмотров.
        return stats_queryset().active().order_by('-views_count', '-id')

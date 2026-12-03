from django.db.models import Count
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.openapi import ERR_UNAUTHORIZED, TAG_SEARCH, validation_error
from apps.listings.models import SearchQuery
from apps.listings.serializers import (
    PopularLimitSerializer,
    PopularSearchSerializer,
    SearchQuerySerializer,
)


@extend_schema_view(get=extend_schema(
    tags=[TAG_SEARCH],
    summary='List popular search keywords',
    description=(
        'The most frequent search keywords, most popular first. Popularity is the number of **different '
        'signed-in users** who searched for a keyword, so repeating a search does not raise it. '
        'Anonymous searches are not counted. The list is not paginated.'
    ),
    auth=[],
    parameters=[OpenApiParameter(
        'limit', OpenApiTypes.INT, default=10, description='Maximum number of keywords (1-100).')],
    responses={
        200: PopularSearchSerializer(many=True),
        400: validation_error({'limit': ['Ensure this value is less than or equal to 100.']}),
    },
))
class PopularSearchesView(APIView):
    """GET listings/searches/popular/?limit=10 — самые частые поисковые слова."""

    permission_classes = [AllowAny]  # публично

    def get(self, request):
        params = PopularLimitSerializer(data=request.query_params)
        params.is_valid(raise_exception=True)

        # SELECT keyword, COUNT(DISTINCT user_id) FROM search_history GROUP BY keyword ORDER BY count DESC.
        # Считаем РАЗНЫХ пользователей, а не строки: иначе один человек повторным поиском
        # поднимает слово в топ. Анонимные запросы (user=NULL) в популярность не входят.
        # values('keyword') ДО annotate() задаёт GROUP BY. order_by() обязателен: у модели есть
        # ordering = ['-created_at'], и без явной сортировки created_at попал бы в GROUP BY,
        # группы разъехались бы по каждой строке и счётчики всегда были бы равны 1.
        queryset = (
            SearchQuery.objects.filter(user__isnull=False)
            .values('keyword')
            .annotate(count=Count('user', distinct=True))
            .order_by('-count', 'keyword')[:params.validated_data['limit']]
        )
        return Response(PopularSearchSerializer(queryset, many=True).data)


@extend_schema_view(get=extend_schema(
    tags=[TAG_SEARCH],
    summary='List my search history',
    description='Keywords the current user searched for, newest first. Paginated.',
    responses={200: SearchQuerySerializer, 401: ERR_UNAUTHORIZED},
))
class MySearchesView(ListAPIView):
    """GET listings/searches/my/ — история поиска текущего пользователя (новые первыми)."""

    permission_classes = [IsAuthenticated]
    serializer_class = SearchQuerySerializer

    def get_queryset(self):
        return SearchQuery.objects.filter(user=self.request.user)

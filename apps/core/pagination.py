from rest_framework.pagination import PageNumberPagination


class DefaultPagination(PageNumberPagination):
    """One pagination class for the whole API: ?page=2&page_size=20.

    Without pagination GET /listings/ with 100,000 listings would return everything at once:
    slow for the server, the DB and the client. The maximum of 100 protects against ?page_size=10000000.
    """

    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100
    # Beschreibungen für die OpenAPI-Dokumentation (Query-Parameter page und page_size).
    page_query_description = 'Page number (starts at 1).'
    page_size_query_description = 'Number of results per page (default 10, maximum 100).'

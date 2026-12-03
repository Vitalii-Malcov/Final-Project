from django.http import JsonResponse


def not_found(request, exception=None):
    """Return JSON instead of the Django 404 HTML page: our client is Postman/a frontend."""
    return JsonResponse({'detail': 'Not found.'}, status=404)


def server_error(request):
    """The same for 500. We do not expose error details: they are only in the server logs."""
    return JsonResponse({'detail': 'Internal server error.'}, status=500)

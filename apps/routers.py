from django.urls import include, path

# A single point where the API is assembled. The api/v1/ prefix is added by config/urls.py.
urlpatterns = [
    path('auth/', include('apps.users.urls')),
    # Reviews are nested in the listing; they come BEFORE the general listings/ so that it is clear:
    # listings/<id>/reviews/ is handled by the reviews app, not by listings.
    path('listings/<uuid:listing_id>/reviews/', include('apps.reviews.urls')),
    path('listings/', include('apps.listings.urls')),
    path('bookings/', include('apps.bookings.urls')),
]

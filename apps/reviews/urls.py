from django.urls import path

from apps.reviews import views

# Included in routers.py with the prefix listings/<uuid:listing_id>/reviews/,
# so the path here is empty.
urlpatterns = [
    path('', views.ListingReviewListCreateView.as_view(), name='listing-reviews'),
]

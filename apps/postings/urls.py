from django.urls import path

from . import views

app_name = "postings"
urlpatterns = [
    path("", views.discover, name="discover"),
    path("<int:pk>/", views.posting_detail, name="detail"),
    # The fact tiles post the review's id, so the URL needs no posting id.
    path("review/", views.review_field, name="review"),
]

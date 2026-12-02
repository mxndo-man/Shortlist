from django.urls import path

from . import views

app_name = "notifications"
urlpatterns = [
    path("", views.NotificationListView.as_view(), name="list"),
    path("mark-all-read/", views.MarkAllReadView.as_view(), name="mark_all_read"),
    path("open/", views.OpenNotificationView.as_view(), name="open_notification"),
    path("searches/", views.SavedSearchListView.as_view(), name="saved_searches"),
    path("searches/save/", views.SaveSearchView.as_view(), name="save_search"),
    path("searches/alerts/", views.ToggleAlertsView.as_view(), name="toggle_alerts"),
    path(
        "searches/delete/",
        views.DeleteSavedSearchView.as_view(),
        name="delete_saved_search",
    ),
]

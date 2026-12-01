from django.urls import path

from . import views

app_name = "tracker"
urlpatterns = [
    path("applications/", views.applications_view, name="applications"),
    path(
        "applications/<int:pk>/",
        views.application_detail_view,
        name="application_detail",
    ),
    path(
        "applications/<int:pk>/delete/",
        views.delete_application_view,
        name="delete_application",
    ),
    path("tasks/", views.tasks_view, name="tasks"),
    path("tasks/<int:pk>/", views.task_detail_view, name="task_detail"),
    path("tasks/<int:pk>/delete/", views.delete_task_view, name="delete_task"),
    # These forms post the ids, so their URLs carry none.
    path("track/", views.track_view, name="track"),
    path("applications/move/", views.move_application_view, name="move_application"),
    path("tasks/add/", views.add_task_view, name="add_task"),
    path("tasks/toggle/", views.toggle_task_view, name="toggle_task"),
]

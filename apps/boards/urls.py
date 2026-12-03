from django.urls import path

from . import views

app_name = "boards"
urlpatterns: list = [
    path("", views.board_list_view, name="list"),
    path("join/", views.join_board_view, name="join"),
    path("new/", views.create_board_view, name="create"),
    path("<int:pk>/", views.board_detail_view, name="detail"),
    # The save menu and comment form post the ids, so these URLs carry none.
    path("save/", views.save_to_board_view, name="save_posting"),
    path("unsave/", views.remove_from_board_view, name="remove_posting"),
    path("comment/", views.comment_view, name="comment"),
    path(
        "comment/<int:comment_id>/delete/",
        views.delete_comment_view,
        name="delete_comment",
    ),
    path("<int:board_id>/leave/", views.leave_board_view, name="leave"),
    path("<int:board_id>/edit/", views.edit_board_view, name="edit"),
    path("<int:board_id>/delete/", views.delete_board_view, name="delete"),
    path(
        "<int:board_id>/remove/<int:user_id>/", views.remove_member_view, name="remove"
    ),
]

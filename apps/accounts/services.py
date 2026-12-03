"""Deleting an account (accounts:delete)."""

from django.db import transaction

from apps.boards.models import Board, Membership
from apps.postings.models import Comment

from .models import CustomUser


def boards_after_delete(
    user: CustomUser,
) -> tuple[list[tuple[Board, CustomUser]], list[Board]]:
    """What deleting this user does to the boards they own, without changing anything.

    Returns (handed_over, deleted): handed_over pairs each shared board with the member who
    becomes its owner (the one who joined first); deleted lists the boards only they are on.
    The confirm page shows this, and delete_account does it.
    """
    handed_over, deleted = [], []
    owned = Membership.objects.filter(user=user, role=Membership.Role.OWNER)
    for membership in owned.select_related("board").order_by("board__name"):
        board = membership.board
        successor = (
            Membership.objects.filter(board=board)
            .exclude(user=user)
            .select_related("user")
            .order_by("joined_at", "pk")
            .first()
        )
        if successor:
            handed_over.append((board, successor.user))
        else:
            deleted.append(board)
    return handed_over, deleted


@transaction.atomic
def delete_account(user: CustomUser) -> None:
    """Delete a user and everything that is only theirs.

    - Boards they own with other members go to the member who joined first; boards only
      they are on are deleted (with their saved postings and comments).
    - Their comments on every board are deleted (as when an owner removes them).
    - CASCADE removes the rest: tracker applications and tasks, saved searches,
      notifications, memberships. Shared records keep a blank author (SET_NULL): the postings
      they saved to a board and facts they checked. A handed-over board's created_by becomes
      the new owner.
    One transaction: all of it happens or none of it does.
    """
    handed_over, deleted = boards_after_delete(user)
    for board, new_owner in handed_over:
        Membership.objects.filter(board=board, user=new_owner).update(
            role=Membership.Role.OWNER
        )
        # created_by is who the "someone joined your board" notification goes to
        # (apps/notifications/signals.py), so it follows the owner.
        Board.objects.filter(pk=board.pk).update(created_by=new_owner)
    for board in deleted:
        board.delete()
    Comment.objects.filter(author=user).delete()
    user.delete()

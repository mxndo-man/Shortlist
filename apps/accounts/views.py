# Create your views here.
# apps/accounts/views.py
from typing import cast

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.forms import BaseModelForm
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import CreateView, FormView, UpdateView

from apps.tracker.models import Application

from .forms import CustomUserCreationForm, DeleteAccountForm, ProfileForm
from .models import CustomUser
from .services import boards_after_delete, delete_account


class SignUpView(CreateView):
    form_class = CustomUserCreationForm
    template_name = "accounts/signup.html"
    success_url = reverse_lazy("home")

    def form_valid(self, form: BaseModelForm) -> HttpResponse:
        response = super().form_valid(form)
        login(self.request, cast(CustomUser, form.instance))
        return response


class ProfileView(LoginRequiredMixin, UpdateView):
    form_class = ProfileForm
    template_name = "accounts/profile.html"
    success_url = reverse_lazy("accounts:profile")

    def get_object(self, queryset=None) -> CustomUser:
        # LoginRequiredMixin guarantees a logged-in user, so this is never AnonymousUser.
        return cast(CustomUser, self.request.user)


class DeleteAccountView(LoginRequiredMixin, FormView):
    """Settings > Delete account: shows what goes, then deletes after the password is typed."""

    form_class = DeleteAccountForm
    template_name = "accounts/delete.html"

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def get_context_data(self, **kwargs):
        user = cast(CustomUser, self.request.user)
        handed_over, deleted = boards_after_delete(user)
        return super().get_context_data(
            handed_over=handed_over,
            deleted_boards=deleted,
            application_count=Application.objects.filter(user=user).count(),
            **kwargs,
        )

    def form_valid(self, form) -> HttpResponse:
        user = cast(CustomUser, self.request.user)
        logout(
            self.request
        )  # ends the session first, so nothing runs as a deleted user
        delete_account(user)
        messages.success(self.request, "Your account has been deleted.")
        return redirect("landing")
